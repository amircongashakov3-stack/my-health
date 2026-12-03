"""Stage 17: single-instance locks for periodic jobs (scheduler, backups).

PostgreSQL: a session-level advisory lock (works across containers and hosts).
SQLite (one host): an exclusive file lock. Both are released automatically if the
process dies, so a crashed run never blocks the next one.
"""

import contextlib
import fcntl
import hashlib
import os
import tempfile

from django.db import connection


@contextlib.contextmanager
def single_instance(name):
    """Yield True if this process holds the lock, False if another run is active."""
    if connection.vendor == 'postgresql':
        key = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], 'big', signed=True)
        with connection.cursor() as c:
            c.execute('SELECT pg_try_advisory_lock(%s)', [key])
            got = c.fetchone()[0]
        try:
            yield got
        finally:
            if got:
                with connection.cursor() as c:
                    c.execute('SELECT pg_advisory_unlock(%s)', [key])
        return
    path = os.path.join(os.environ.get('MYHEALTH_LOCK_DIR', tempfile.gettempdir()), f'myhealth-{name}.lock')
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
