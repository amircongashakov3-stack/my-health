"""Restore a backup into an EMPTY folder outside the application and verify it.

    python manage.py backup_restore BACKUP_FILE --into /restore/2026-12-01

Never restores over the working database or storage. SQLite backups are verified
automatically (row counts + checksums of every table). PostgreSQL dumps: load the
extracted database/db.pgdump into a NEW database with pg_restore, then run
`manage.py backup_verify_db --metadata <folder>/metadata.json` against it.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.core import backup


class Command(BaseCommand):
    help = 'Decrypt, extract and verify a backup into an empty directory (never over live data).'

    def add_arguments(self, parser):
        parser.add_argument('file')
        parser.add_argument('--into', required=True)
        parser.add_argument('--check-only', action='store_true', help='Only verify the checksum file.')

    def handle(self, *args, **options):
        try:
            if options['check_only']:
                backup.verify_checksum(options['file'])
                self.stdout.write('checksum ok')
                return
            meta = backup.restore(options['file'], options['into'])
        except backup.BackupError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(f"restored {meta['created_at']} ({meta['database_vendor']}, "
                          f"{sum(t['count'] for t in meta['tables'].values())} records)")
        if meta['database_vendor'] == 'sqlite':
            problems = backup.verify_restored_sqlite(options['into'], meta)
            if problems:
                raise CommandError(f'verification FAILED for {len(problems)} tables: '
                                   + ', '.join(p['model'] for p in problems))
            self.stdout.write(f"verified: {len(meta['tables'])} tables match counts and checksums")
        else:
            self.stdout.write('next: pg_restore into a NEW database, then backup_verify_db')
