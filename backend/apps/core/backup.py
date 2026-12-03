"""Stage 17: encrypted backups of the database, private medical files and metadata.

Archive = tar.gz of
    database/db.sqlite3  (SQLite online-backup copy)  or  database/db.pgdump (pg_dump -Fc)
    private_media/...    (prescriptions, lab reports, family photos)
    media/...            (profile photos)
    metadata.json        (app version, migrations, per-table counts + SHA-256 fingerprints; no values, no secrets)
streamed through AES-256-GCM in 1 MiB chunks (key: BACKUP_ENCRYPTION_KEYS, separate from every
other key). Each chunk is authenticated; the final chunk is marked, so truncation or reordering
is detected. A .sha256 file of the encrypted archive allows integrity checks without the key.

Nothing is ever deleted automatically: `backup_prune` lists candidates and deletes only with --confirm.
"""

import base64
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import tarfile
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

MAGIC = b'MYHB1'
CHUNK = 1024 * 1024
NAME_PREFIX = 'myhealth-'
SUFFIX = '.mhb'


class BackupError(Exception):
    pass


# ------------------------------------------------------------------ keys
def _keys():
    raw = getattr(settings, 'BACKUP_ENCRYPTION_KEYS', [])
    if not raw:
        raise ImproperlyConfigured('BACKUP_ENCRYPTION_KEYS is not set (generate with '
                                   'manage.py backup_create --generate-key).')
    keys = []
    for item in raw:
        key = base64.urlsafe_b64decode(item.encode())
        if len(key) != 32:
            raise ImproperlyConfigured('Each BACKUP_ENCRYPTION_KEYS entry must be 32 bytes (url-safe base64).')
        keys.append(key)
    return keys


def key_id(key):
    return hashlib.sha256(b'myhealth-backup-key:' + key).digest()[:4]


def generate_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


# ------------------------------------------------------------------ streaming AES-GCM
class EncryptingWriter:
    """File-like sink: buffers plaintext and writes authenticated chunks to `out`."""

    def __init__(self, out, key):
        self.out, self.aead, self.buf, self.counter = out, AESGCM(key), bytearray(), 0
        self.prefix = os.urandom(8)
        self.header = MAGIC + key_id(key) + self.prefix
        out.write(self.header)

    def write(self, data):
        self.buf += data
        while len(self.buf) > CHUNK:
            self._emit(bytes(self.buf[:CHUNK]), final=False)
            del self.buf[:CHUNK]
        return len(data)

    def _emit(self, chunk, final):
        nonce = self.prefix + struct.pack('!I', self.counter)
        self.counter += 1
        sealed = self.aead.encrypt(nonce, chunk, self.header + (b'\x01' if final else b'\x00'))
        self.out.write(struct.pack('!I', len(sealed)) + sealed)

    def close(self):
        self._emit(bytes(self.buf), final=True)
        self.buf.clear()

    def flush(self):
        pass


def decrypt_stream(src, dst):
    header = src.read(len(MAGIC) + 4 + 8)
    if not header.startswith(MAGIC):
        raise BackupError('Not a MY HEALTH backup file.')
    kid, prefix = header[len(MAGIC):len(MAGIC) + 4], header[len(MAGIC) + 4:]
    key = next((k for k in _keys() if key_id(k) == kid), None)
    if key is None:
        raise BackupError('None of the configured BACKUP_ENCRYPTION_KEYS opens this backup.')
    aead, counter = AESGCM(key), 0
    while True:
        size_raw = src.read(4)
        if len(size_raw) != 4:
            raise BackupError('Backup is truncated.')
        sealed = src.read(struct.unpack('!I', size_raw)[0])
        nonce = prefix + struct.pack('!I', counter)
        counter += 1
        try:
            chunk = aead.decrypt(nonce, sealed, header + b'\x00')
            final = False
        except Exception:
            try:
                chunk = aead.decrypt(nonce, sealed, header + b'\x01')
                final = True
            except Exception:
                raise BackupError('Backup is corrupted or was modified.') from None
        dst.write(chunk)
        if final:
            if src.read(1):
                raise BackupError('Unexpected data after the end of the backup.')
            return


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(CHUNK), b''):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------ create
def backup_dir():
    path = Path(settings.BACKUP_DIR)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def _dump_database(workdir):
    """Returns (path inside workdir, fingerprint) taken from one consistent snapshot."""
    from . import dbverify
    if connection.vendor == 'sqlite':
        target = workdir / 'db.sqlite3'
        connection.ensure_connection()
        dst = sqlite3.connect(target)
        with dst:
            connection.connection.backup(dst)      # SQLite online backup: a consistent copy
        dst.close()
        alias = dbverify.add_sqlite_alias('backup_snapshot', target)
        try:
            return target, dbverify.fingerprint(alias)
        finally:
            dbverify.drop_alias(alias)
    if connection.vendor == 'postgresql':
        target = workdir / 'db.pgdump'
        db = settings.DATABASES['default']
        env = dict(os.environ, PGPASSWORD=db.get('PASSWORD') or '', PGSSLMODE=db.get('OPTIONS', {}).get('sslmode', 'prefer'))
        with transaction.atomic():
            with connection.cursor() as c:
                c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                c.execute('SELECT pg_export_snapshot()')
                snapshot = c.fetchone()[0]
            cmd = [settings.BACKUP_PG_DUMP, '-Fc', '--no-owner', '--no-privileges', f'--snapshot={snapshot}',
                   '-h', db.get('HOST') or 'localhost', '-p', str(db.get('PORT') or 5432),
                   '-U', db.get('USER') or '', '-f', str(target), db['NAME']]
            result = subprocess.run(cmd, env=env, capture_output=True, timeout=settings.BACKUP_TIMEOUT)
            if result.returncode != 0:
                # stderr may name the host/database but never contains the password (sent via env).
                raise BackupError('pg_dump failed (exit %s).' % result.returncode)
            return target, dbverify.fingerprint('default')
    raise BackupError('Unsupported database engine for backups.')


def create(now=None):
    """Create one encrypted backup; returns a dict with name, size and sha256."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    key = _keys()[0]
    out_dir = backup_dir()
    name = NAME_PREFIX + now.strftime('%Y%m%dT%H%M%SZ') + SUFFIX
    final = out_dir / name
    partial = out_dir / (name + '.partial')
    old_umask = os.umask(0o077)
    workdir = Path(tempfile.mkdtemp(prefix='myhealth-backup-', dir=settings.BACKUP_TEMP_DIR or None))
    try:
        db_file, fp = _dump_database(workdir)
        metadata = {
            'format': 1, 'created_at': now.isoformat(), 'app_version': settings.APP_VERSION,
            'database_vendor': connection.vendor, 'database_file': 'database/' + db_file.name,
            'migrations': sorted(f'{m.app}.{m.name}' for m in MigrationRecorder.Migration.objects.all()),
            'tables': fp,
        }
        meta_path = workdir / 'metadata.json'
        meta_path.write_text(json.dumps(metadata, indent=1, sort_keys=True))
        with open(partial, 'wb') as raw:
            writer = EncryptingWriter(raw, key)
            with tarfile.open(fileobj=writer, mode='w|gz') as tar:
                tar.add(meta_path, arcname='metadata.json')
                tar.add(db_file, arcname=metadata['database_file'])
                for arc, folder in (('private_media', settings.PRIVATE_MEDIA_ROOT), ('media', settings.MEDIA_ROOT)):
                    if Path(folder).exists():
                        tar.add(folder, arcname=arc)
            writer.close()
            raw.flush()
            os.fsync(raw.fileno())
        os.chmod(partial, 0o600)
        os.replace(partial, final)
        digest = sha256_file(final)
        (out_dir / (name + '.sha256')).write_text(f'{digest}  {name}\n')
        info = {'ok': True, 'name': name, 'size': final.stat().st_size, 'sha256': digest,
                'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                'records': sum(t['count'] for t in fp.values())}
        _write_status(info)
        return info
    except Exception as exc:
        partial.unlink(missing_ok=True)
        _write_status({'ok': False, 'error': type(exc).__name__,
                       'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat()})
        raise
    finally:
        shutil.rmtree(workdir, ignore_errors=True)    # plaintext dump never outlives the run
        os.umask(old_umask)


def _write_status(info):
    path = backup_dir() / 'last_backup.json'
    path.write_text(json.dumps(info))
    os.chmod(path, 0o600)


def last_status():
    try:
        return json.loads((Path(settings.BACKUP_DIR) / 'last_backup.json').read_text())
    except (OSError, ValueError):
        return None


def list_backups():
    folder = Path(settings.BACKUP_DIR)
    return sorted(folder.glob(NAME_PREFIX + '*' + SUFFIX)) if folder.exists() else []


# ------------------------------------------------------------------ verify / restore
def verify_checksum(path):
    path = Path(path)
    side = path.with_name(path.name + '.sha256')
    if not side.exists():
        raise BackupError('Checksum file is missing.')
    expected = side.read_text().split()[0]
    if sha256_file(path) != expected:
        raise BackupError('Checksum mismatch: the backup file was changed or damaged.')


def _protected_paths():
    db = settings.DATABASES['default']
    paths = [Path(settings.BASE_DIR), Path(settings.PRIVATE_MEDIA_ROOT), Path(settings.MEDIA_ROOT)]
    if db['ENGINE'].endswith('sqlite3'):
        paths.append(Path(db['NAME']).parent)
    return [p.resolve() for p in paths]


def restore(path, into):
    """Decrypt + extract into an EMPTY directory outside the application. Never touches the live
    database or storage. Returns the parsed metadata."""
    into = Path(into).resolve()
    for p in _protected_paths():
        if into == p or p in into.parents or into in p.parents:
            raise BackupError('Refusing to restore into or over the working application folders.')
    if into.exists() and any(into.iterdir()):
        raise BackupError('Target directory must be empty.')
    into.mkdir(parents=True, exist_ok=True, mode=0o700)
    verify_checksum(path)
    plain = into / '.archive.tar.gz'
    old_umask = os.umask(0o077)
    try:
        with open(path, 'rb') as src, open(plain, 'wb') as dst:
            decrypt_stream(src, dst)
        with tarfile.open(plain, 'r:gz') as tar:
            tar.extractall(into, filter='data')     # no absolute paths, links out of tree or devices
    finally:
        plain.unlink(missing_ok=True)
        os.umask(old_umask)
    return json.loads((into / 'metadata.json').read_text())


def verify_restored_sqlite(into, metadata):
    """Compare a restored SQLite copy with the fingerprints stored at backup time."""
    from . import dbverify
    alias = dbverify.add_sqlite_alias('restored_check', Path(into) / metadata['database_file'])
    try:
        return dbverify.compare(metadata['tables'], dbverify.fingerprint(alias))
    finally:
        dbverify.drop_alias(alias)
