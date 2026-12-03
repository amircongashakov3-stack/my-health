"""Import medicine product data for an existing, non-DEMO source from a JSON file.

    python manage.py import_medicines --source CODE --file data.json [--dry-run]

Offline only. A source is created by an administrator with
``provides_product_data`` set and its jurisdiction filled in."""

from django.core.management.base import BaseCommand, CommandError

from apps.alternatives.sources.base import ImportRefused
from apps.alternatives.sources.file_import import import_file
from apps.pharmacies.models import DataSource

from .load_demo_medicines import _report


class Command(BaseCommand):
    help = 'Import medicine products from a JSON file (offline).'

    def add_arguments(self, parser):
        parser.add_argument('--source', required=True)
        parser.add_argument('--file', required=True)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        source = DataSource.objects.filter(code=options['source']).first()
        if source is None:
            raise CommandError(f'Unknown source: {options["source"]}')
        try:
            run = import_file(source, options['file'], dry_run=options['dry_run'])
        except ImportRefused as exc:
            raise CommandError(str(exc))
        _report(self, run)
