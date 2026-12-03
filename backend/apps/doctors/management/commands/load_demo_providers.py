"""Load fictional DEMO doctors and clinics (idempotent).

    python manage.py load_demo_providers --city Dushanbe
    python manage.py load_demo_providers --all
"""

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import City
from apps.doctors.sources import demo


class Command(BaseCommand):
    help = 'Load fictional DEMO doctors and clinics (never presented as real).'

    def add_arguments(self, parser):
        parser.add_argument('--city')
        parser.add_argument('--all', action='store_true')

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
            clinics, doctors = demo.load_city(city)
            self.stdout.write(f'{city}: {clinics} DEMO clinics, {doctors} DEMO doctors')
