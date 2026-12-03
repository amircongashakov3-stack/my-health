"""Import real pharmacy locations from OpenStreetMap (no prices or stock).

    python manage.py import_osm_pharmacies --city Dushanbe [--endpoint URL]

Respect the Overpass rules: run it by hand, one city at a time; if the
server is busy (HTTP 429/406/5xx) wait and try later.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import City
from apps.pharmacies.sources import osm
from apps.pharmacies.sources.base import SourceError


class Command(BaseCommand):
    help = 'Import pharmacy locations for one city from OpenStreetMap (Overpass API).'

    def add_arguments(self, parser):
        parser.add_argument('--city', required=True)
        parser.add_argument('--endpoint', help='Overpass interpreter URL (default: settings.OVERPASS_ENDPOINT)')

    def handle(self, *args, **options):
        city = City.objects.select_related('country').filter(name__iexact=options['city']).first()
        if city is None:
            raise CommandError(f'Unknown city: {options["city"]}')
        try:
            result = osm.import_city(city, endpoint=options.get('endpoint'))
        except SourceError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(
            f'{city}: {result.created} new, {result.updated} updated, {result.skipped} skipped, '
            f'{result.deactivated} no longer listed. Data © OpenStreetMap contributors (ODbL).'))
