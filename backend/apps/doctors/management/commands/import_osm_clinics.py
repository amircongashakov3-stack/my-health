"""Import clinic locations from a saved Overpass JSON file (offline, no network).

    python manage.py import_osm_clinics --city Dushanbe --file overpass.json
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import City
from apps.doctors.sources import osm


class Command(BaseCommand):
    help = 'Import OpenStreetMap clinic locations from a local JSON file.'

    def add_arguments(self, parser):
        parser.add_argument('--city', required=True)
        parser.add_argument('--file', required=True)

    def handle(self, *args, **options):
        city = City.objects.select_related('country').filter(name__iexact=options['city']).first()
        if city is None:
            raise CommandError(f'Unknown city: {options["city"]}')
        path = Path(options['file'])
        if not path.is_file() or path.stat().st_size > 50 * 1024 * 1024:
            raise CommandError('File not found or larger than 50 MB.')
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise CommandError('The file is not valid UTF-8 JSON.')
        created, updated, skipped = osm.import_payload(city, payload)
        self.stdout.write(f'{city}: {created} created, {updated} updated, {skipped} skipped (OpenStreetMap)')
