"""Find (and optionally delete) prescription files with no database record.

Usage:
    python manage.py cleanup_private_media           # report only
    python manage.py cleanup_private_media --delete  # remove orphans
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.prescriptions.models import PrescriptionDocument


class Command(BaseCommand):
    help = 'Report or delete prescription document files that have no database record.'

    def add_arguments(self, parser):
        parser.add_argument('--delete', action='store_true', help='Delete the orphaned files.')

    def handle(self, *args, **options):
        root = Path(settings.PRIVATE_MEDIA_ROOT)
        folder = root / 'prescriptions'
        if not folder.exists():
            self.stdout.write('No prescription files.')
            return
        known = set(PrescriptionDocument.objects.values_list('file', flat=True))
        orphans = [path for path in folder.rglob('*')
                   if path.is_file() and path.relative_to(root).as_posix() not in known]
        for path in orphans:
            # Only the relative path is printed — never file contents.
            self.stdout.write(f'orphan: {path.relative_to(root).as_posix()}')
            if options['delete']:
                path.unlink()
        action = 'Deleted' if options['delete'] else 'Found'
        self.stdout.write(self.style.SUCCESS(f'{action} {len(orphans)} orphaned file(s).'))
