"""Stage 17: infrastructure tests — malware scanning, encrypted backups, health, scheduler lock.

Synthetic data only. The "virus" is the standard EICAR antivirus test string (harmless);
clamd is simulated by a local socket server speaking the real INSTREAM protocol.
"""

import io
import json
import os
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from apps.core import backup, dbverify, health, malware
from apps.core.locks import single_instance
from apps.core.models import AuditLog

# Standard EICAR test file, assembled at runtime so this source file is not itself flagged.
EICAR = ('X5O!P%@AP[4\\PZX54(P^)7CC)7}$' + 'EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*').encode()


class FakeClamd:
    """Minimal clamd: PING -> PONG, INSTREAM -> FOUND if the EICAR string is present."""

    def __init__(self, reply_override=None):
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.reply_override = reply_override
        self.received = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                cmd = b''
                while not cmd.endswith(b'\0'):
                    cmd += conn.recv(1)
                if cmd == b'zPING\0':
                    conn.sendall(b'PONG\0')
                    continue
                data = b''
                while True:
                    size = struct.unpack('!L', self._read(conn, 4))[0]
                    if not size:
                        break
                    data += self._read(conn, size)
                self.received.append(len(data))
                reply = self.reply_override or (b'stream: Eicar-Test-Signature FOUND\0' if EICAR in data
                                                else b'stream: OK\0')
                conn.sendall(reply)

    @staticmethod
    def _read(conn, n):
        buf = b''
        while len(buf) < n:
            buf += conn.recv(n - len(buf))
        return buf

    def close(self):
        self.sock.close()


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class MalwareScanningTests(TestCase):
    def setUp(self):
        from django.utils import translation
        self.enterContext(translation.override('en'))     # messages are asserted in English
        self.clamd = FakeClamd()
        self.addCleanup(self.clamd.close)
        self.private = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.private, True)

    def scanner(self, **extra):
        return override_settings(MALWARE_SCANNER='clamd', MALWARE_SCANNER_HOST='127.0.0.1',
                                 MALWARE_SCANNER_PORT=self.clamd.port, MALWARE_SCANNER_SOCKET='',
                                 MALWARE_SCANNER_TIMEOUT=5, PRIVATE_MEDIA_ROOT=self.private, **extra)

    def test_infected_upload_rejected_before_storage_or_ocr(self):
        from django.contrib.auth import get_user_model
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.prescriptions.models import Prescription, PrescriptionDocument
        user = get_user_model().objects.create_user(email='scan@example.test', password='Synthetic-pass-123')
        self.client.force_login(user)
        with self.scanner():
            from unittest import mock
            with mock.patch('apps.ai_assistant.services.ocr.recognise_document') as ocr:
                response = self.client.post(reverse('prescriptions:scan'), {
                    'document': SimpleUploadedFile('rx.png', EICAR, content_type='image/png'), 'method': 'local'})
                ocr.assert_not_called()
        self.assertContains(response, 'rejected by the virus scanner')
        self.assertFalse(Prescription.objects.exists())
        self.assertFalse(PrescriptionDocument.objects.exists())
        self.assertEqual([p for p in self.private.rglob('*') if p.is_file()], [])
        log = AuditLog.objects.get(action=AuditLog.Action.MALWARE_BLOCKED)
        self.assertEqual(log.metadata, {'signature': 'Eicar-Test-Signature'})

    def test_clean_file_passes_and_scanner_status(self):
        with self.scanner():
            self.assertIsNone(malware.scan_bytes(b'%PDF-1.4 synthetic clean bytes'))
            self.assertEqual(malware.status(), 'ok')
        self.assertEqual(self.clamd.received[-1], len(b'%PDF-1.4 synthetic clean bytes'))
        self.assertEqual(malware.status(), 'off')       # development default

    def test_fail_closed_when_unavailable_or_error(self):
        from django.core.exceptions import ValidationError
        with override_settings(MALWARE_SCANNER='clamd', MALWARE_SCANNER_HOST='127.0.0.1',
                               MALWARE_SCANNER_PORT=free_port(), MALWARE_SCANNER_SOCKET='',
                               MALWARE_SCANNER_TIMEOUT=2):
            with self.assertRaisesMessage(ValidationError, 'could not be checked'):
                malware.check(b'anything')
            self.assertEqual(malware.status(), 'unavailable')
        bad = FakeClamd(reply_override=b'INSTREAM size limit exceeded. ERROR\0')
        self.addCleanup(bad.close)
        with override_settings(MALWARE_SCANNER='clamd', MALWARE_SCANNER_PORT=bad.port, MALWARE_SCANNER_SOCKET=''):
            with self.assertRaisesMessage(ValidationError, 'could not be checked'):
                malware.check(b'x' * 10)

    def test_avatar_is_scanned(self):
        from django.core.exceptions import ValidationError
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.accounts.validators import sanitize_avatar
        with self.scanner():
            with self.assertRaisesMessage(ValidationError, 'virus scanner'):
                sanitize_avatar(SimpleUploadedFile('a.png', EICAR, content_type='image/png'))


@unittest.skipUnless(os.environ.get('DB_ENGINE', 'sqlite') == 'sqlite', 'PostgreSQL backups use pg_dump (manual test)')
class BackupTests(TransactionTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for d in ('private', 'media', 'backups', 'restore'):
            (self.tmp / d).mkdir()
        (self.tmp / 'private' / 'prescriptions').mkdir()
        (self.tmp / 'private' / 'prescriptions' / 'doc.pdf').write_bytes(b'%PDF-1.4 synthetic document')
        self.settings_cm = override_settings(
            BACKUP_ENCRYPTION_KEYS=[backup.generate_key()], BACKUP_DIR=self.tmp / 'backups',
            PRIVATE_MEDIA_ROOT=self.tmp / 'private', MEDIA_ROOT=self.tmp / 'media')
        self.settings_cm.enable()
        self.addCleanup(self.settings_cm.disable)
        from django.contrib.auth import get_user_model

        from apps.health.models import Measurement
        self.user = get_user_model().objects.create_user(email='backup@example.test', password='Synthetic-pass-123')
        Measurement.objects.create(user=self.user, kind='weight', value='72.40', measured_at='2026-11-30T08:00:00Z')

    def test_backup_roundtrip_is_encrypted_verified_and_private(self):
        info = backup.create()
        path = self.tmp / 'backups' / info['name']
        self.assertEqual(oct(path.stat().st_mode & 0o777), '0o600')
        blob = path.read_bytes()
        self.assertNotIn(b'backup@example.test', blob)            # encrypted, not just compressed
        self.assertNotIn(b'synthetic document', blob)
        self.assertEqual(backup.last_status()['ok'], True)
        self.assertEqual(health.backups()['status'], 'ok')

        meta = backup.restore(path, self.tmp / 'restore' / 'r1')
        self.assertEqual(backup.verify_restored_sqlite(self.tmp / 'restore' / 'r1', meta), [])
        self.assertEqual((self.tmp / 'restore' / 'r1' / 'private_media' / 'prescriptions' / 'doc.pdf').read_bytes(),
                         b'%PDF-1.4 synthetic document')
        self.assertGreaterEqual(meta['tables']['health.measurement']['count'], 1)
        self.assertNotIn('SECRET', json.dumps(meta).upper().replace('SECRETS', ''))

    def test_tampering_wrong_key_and_unsafe_targets_refused(self):
        info = backup.create()
        path = self.tmp / 'backups' / info['name']
        with self.assertRaisesMessage(backup.BackupError, 'working application'):
            backup.restore(path, settings.BASE_DIR / 'restore-here')
        with self.assertRaisesMessage(backup.BackupError, 'working application'):
            backup.restore(path, self.tmp / 'private' / 'x')
        (self.tmp / 'restore' / 'busy').mkdir()
        (self.tmp / 'restore' / 'busy' / 'f').write_text('x')
        with self.assertRaisesMessage(backup.BackupError, 'must be empty'):
            backup.restore(path, self.tmp / 'restore' / 'busy')
        with override_settings(BACKUP_ENCRYPTION_KEYS=[backup.generate_key()]):
            with self.assertRaisesMessage(backup.BackupError, 'None of the configured'):
                backup.restore(path, self.tmp / 'restore' / 'r2')
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 1
        path.write_bytes(bytes(data))
        with self.assertRaisesMessage(backup.BackupError, 'Checksum mismatch'):
            backup.restore(path, self.tmp / 'restore' / 'r3')
        # Integrity is also enforced by the cipher, even if the checksum file is replaced too.
        (path.with_name(path.name + '.sha256')).write_text(backup.sha256_file(path) + '  x\n')
        with self.assertRaisesMessage(backup.BackupError, 'corrupted'):
            backup.restore(path, self.tmp / 'restore' / 'r4')

    def test_stream_truncation_detected(self):
        key = backup.generate_key()
        with override_settings(BACKUP_ENCRYPTION_KEYS=[key]):
            out = io.BytesIO()
            w = backup.EncryptingWriter(out, backup._keys()[0])
            w.write(os.urandom(backup.CHUNK * 2 + 5))
            w.close()
            whole = out.getvalue()
            backup.decrypt_stream(io.BytesIO(whole), io.BytesIO())
            cut = whole[:len(backup.MAGIC) + 12 + 4 + backup.CHUNK + 16]      # first chunk only
            with self.assertRaisesMessage(backup.BackupError, 'truncated'):
                backup.decrypt_stream(io.BytesIO(cut), io.BytesIO())

    def test_prune_is_dry_run_by_default(self):
        backup.create()
        out = io.StringIO()
        call_command('backup_prune', '--days', '1', stdout=out)
        self.assertIn('dry run', out.getvalue())
        self.assertEqual(len(backup.list_backups()), 1)

    def test_backup_fails_safely_without_key(self):
        from django.core.exceptions import ImproperlyConfigured
        with override_settings(BACKUP_ENCRYPTION_KEYS=[]):
            with self.assertRaises(ImproperlyConfigured):
                backup.create()
        self.assertEqual(backup.list_backups(), [])


class HealthAndSchedulerTests(TestCase):
    def test_public_probes_reveal_nothing(self):
        for path in ('/healthz', '/readyz'):
            response = self.client.get(path, HTTP_HOST='unlisted-host.invalid')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'status': 'ok'})
            self.assertEqual(response['Cache-Control'], 'no-store')

    def test_health_report_has_no_secrets_or_paths(self):
        data = health.report()
        text = json.dumps(data, default=str)
        for secret in (settings.SECRET_KEY, *settings.MFA_ENCRYPTION_KEYS, str(settings.BASE_DIR),
                       str(settings.PRIVATE_MEDIA_ROOT)):
            self.assertNotIn(secret, text)
        self.assertIn('requests', data)
        self.assertEqual(data['push'], 'placeholder')

    def test_scheduler_runs_without_web_server_and_skips_overlap(self):
        from apps.platform_admin.models import JobRun
        out = io.StringIO()
        call_command('run_notifications', stdout=out)
        self.assertTrue(JobRun.objects.get(name='run_notifications').ok)
        self.assertEqual(health.scheduler()['status'], 'ok')
        with single_instance('run_notifications') as got:
            self.assertTrue(got)
            if connection.vendor == 'sqlite':          # second holder in this process is refused
                with single_instance('run_notifications') as again:
                    self.assertFalse(again)
                out = io.StringIO()
                call_command('run_notifications', stdout=out)
                self.assertIn('skipped', out.getvalue())
        self.assertEqual(JobRun.objects.filter(name='run_notifications').count(), 1)

    def test_database_fingerprint_detects_value_change(self):
        from django.contrib.auth import get_user_model

        from apps.health.models import Measurement
        user = get_user_model().objects.create_user(email='fp@example.test', password='Synthetic-pass-123')
        m = Measurement.objects.create(user=user, kind='weight', value='70.00', measured_at='2026-11-30T08:00:00Z')
        before = dbverify.fingerprint()
        Measurement.objects.filter(pk=m.pk).update(value='70.01')
        problems = dbverify.compare(before, dbverify.fingerprint())
        self.assertEqual([p['model'] for p in problems], ['health.measurement'])
        self.assertFalse(problems[0]['checksum_match'])


class ProxyClientIpTests(TestCase):
    def test_real_ip_only_believed_from_trusted_proxy(self):
        from django.test import RequestFactory

        from apps.core.audit import client_ip
        rf = RequestFactory()
        spoof = rf.get('/', REMOTE_ADDR='203.0.113.7', HTTP_X_REAL_IP='198.51.100.1')
        proxied = rf.get('/', REMOTE_ADDR='172.20.0.5', HTTP_X_REAL_IP='198.51.100.1')
        garbage = rf.get('/', REMOTE_ADDR='172.20.0.5', HTTP_X_REAL_IP='not-an-ip')
        self.assertEqual(client_ip(proxied), '172.20.0.5')              # no proxy configured
        with override_settings(TRUSTED_PROXY_CIDRS=['172.16.0.0/12']):
            self.assertEqual(client_ip(spoof), '203.0.113.7')           # direct client cannot spoof
            self.assertEqual(client_ip(proxied), '198.51.100.1')
            self.assertEqual(client_ip(garbage), '172.20.0.5')
