"""Compare the CURRENT database (DB_* settings) with backup metadata or with a SQLite file.

    python manage.py backup_verify_db --metadata restore/metadata.json   # after pg_restore
    python manage.py backup_verify_db --source old/db.sqlite3            # after SQLite -> PostgreSQL transfer

Prints table names and counts only — never values.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from apps.core import dbverify


class Command(BaseCommand):
    help = 'Verify record counts and value checksums of every table.'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument('--metadata')
        group.add_argument('--source')

    def handle(self, *args, **options):
        if options['metadata']:
            with open(options['metadata']) as f:
                expected = json.load(f)['tables']
        else:
            alias = dbverify.add_sqlite_alias('transfer_source', options['source'])
            try:
                expected = dbverify.fingerprint(alias)
            finally:
                dbverify.drop_alias(alias)
        actual = dbverify.fingerprint('default')
        problems = dbverify.compare(expected, actual)
        for p in problems:
            self.stdout.write(f"MISMATCH {p['model']}: expected {p['expected_count']}, "
                              f"found {p['actual_count']}, checksum_match={p['checksum_match']}")
        if problems:
            raise CommandError(f'{len(problems)} tables differ.')
        total = sum(t['count'] for t in actual.values())
        self.stdout.write(f'verified: {len(actual)} tables, {total} records, all checksums match')
