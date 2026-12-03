"""Load clearly labelled DEMO pharmacies, catalogue and prices.

    python manage.py load_demo_pharmacies --city Dushanbe
    python manage.py load_demo_pharmacies --all
"""

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import City
from apps.pharmacies.sources import demo


class Command(BaseCommand):
    help = 'Load fictional DEMO pharmacy data (never presented as real).'

    def add_arguments(self, parser):
        parser.add_argument('--city', help='City name, e.g. Dushanbe')
        parser.add_argument('--all', action='store_true', help='All supported cities')

    def handle(self, *args, **options):
        if options['all']:
            cities = City.objects.select_related('country')
        elif options['city']:
            cities = City.objects.select_related('country').filter(name__iexact=options['city'])
            if not cities:
                raise CommandError(f'Unknown city: {options["city"]}')
        else:
            raise CommandError('Give --city NAME or --all.')
        for city in cities:
            result = demo.load_city(city)
            self.stdout.write(f'{city}: {result.created} created, {result.updated} updated (DEMO)')
