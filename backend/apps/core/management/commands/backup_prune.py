"""List (default) or delete (--confirm) encrypted backups older than BACKUP_RETENTION_DAYS.

Nothing is deleted without --confirm; the newest 7 backups are always kept.
"""

import datetime

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core import backup

KEEP_NEWEST = 7


class Command(BaseCommand):
    help = 'Apply the backup retention policy (dry run unless --confirm).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=settings.BACKUP_RETENTION_DAYS)
        parser.add_argument('--confirm', action='store_true')

    def handle(self, *args, **options):
        cutoff = datetime.datetime.now().timestamp() - max(1, options['days']) * 86400
        files = backup.list_backups()
        old = [f for f in files[:-KEEP_NEWEST] if f.stat().st_mtime < cutoff]
        for f in old:
            if options['confirm']:
                f.unlink()
                f.with_name(f.name + '.sha256').unlink(missing_ok=True)
            self.stdout.write(('deleted ' if options['confirm'] else 'would delete ') + f.name)
        self.stdout.write(f'{len(old)} of {len(files)} backups older than {options["days"]} days'
                          + ('' if options['confirm'] else ' (dry run — add --confirm to delete)'))
