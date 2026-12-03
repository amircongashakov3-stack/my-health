"""Create one encrypted backup (database + private files + metadata).

    python manage.py backup_create                 # daily job (cron / compose "backup" service)
    python manage.py backup_create --generate-key  # print a new BACKUP_ENCRYPTION_KEYS value
"""

import logging

from django.core.management.base import BaseCommand, CommandError

from apps.core import backup
from apps.core.locks import single_instance

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Create an encrypted backup of the database and private medical files.'

    def add_arguments(self, parser):
        parser.add_argument('--generate-key', action='store_true')

    def handle(self, *args, **options):
        if options['generate_key']:
            self.stdout.write(backup.generate_key())
            return
        with single_instance('backup') as got:
            if not got:
                raise CommandError('Another backup is running.')
            try:
                info = backup.create()
            except Exception as exc:
                logger.error('Backup failed: %s', type(exc).__name__)
                raise CommandError(f'Backup failed: {type(exc).__name__}') from None
        self.stdout.write(f"backup ok: {info['name']} size={info['size']} records={info['records']}")
