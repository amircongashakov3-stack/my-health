"""Reference data: data-source records and approximate city centres.

City centres are only used to centre the map and to define an import area;
they are not pharmacy data.
"""

from django.db import migrations

CITY_CENTRES = {
    'Dushanbe': (38.5598, 68.7870), 'Khujand': (40.2826, 69.6222), 'Bokhtar': (37.8364, 68.7803),
    'Kulob': (37.9146, 69.7845), 'Istaravshan': (39.9108, 69.0064), 'Khorog': (37.4897, 71.5531),
    'Tashkent': (41.2995, 69.2401), 'Samarkand': (39.6542, 66.9597), 'Bukhara': (39.7681, 64.4556),
    'Namangan': (40.9983, 71.6726), 'Andijan': (40.7821, 72.3442), 'Fergana': (40.3864, 71.7864),
    'Almaty': (43.2389, 76.8897), 'Astana': (51.1694, 71.4491), 'Shymkent': (42.3417, 69.5901),
    'Karaganda': (49.8047, 73.1094), 'Bishkek': (42.8746, 74.5698), 'Osh': (40.5283, 72.7985),
    'Moscow': (55.7558, 37.6173), 'Saint Petersburg': (59.9311, 30.3609), 'Kazan': (55.7887, 49.1221),
    'Novosibirsk': (55.0084, 82.9357), 'Yekaterinburg': (56.8389, 60.6057),
    'Istanbul': (41.0082, 28.9784), 'Ankara': (39.9334, 32.8597), 'Izmir': (38.4237, 27.1428),
    'Antalya': (36.8969, 30.7133), 'Dubai': (25.2048, 55.2708), 'Abu Dhabi': (24.4539, 54.3773),
    'Sharjah': (25.3463, 55.4209), 'Berlin': (52.5200, 13.4050), 'Munich': (48.1351, 11.5820),
    'Hamburg': (53.5511, 9.9937), 'Frankfurt': (50.1109, 8.6821), 'London': (51.5074, -0.1278),
    'Manchester': (53.4808, -2.2426), 'Birmingham': (52.4862, -1.8904), 'Edinburgh': (55.9533, -3.1883),
    'New York': (40.7128, -74.0060), 'Los Angeles': (34.0522, -118.2437), 'Chicago': (41.8781, -87.6298),
    'Houston': (29.7604, -95.3698), 'Miami': (25.7617, -80.1918),
}

SOURCES = [
    dict(code='demo', name='MY HEALTH DEMO data', kind='demo', provides_locations=True,
         provides_prices=True, provides_availability=True, provides_quantity=False,
         license='Fictional sample data', attribution='DEMO — not real pharmacies, prices or stock'),
    dict(code='osm', name='OpenStreetMap', kind='open_data', provides_locations=True,
         provides_prices=False, provides_availability=False, provides_quantity=False,
         license='ODbL 1.0', attribution='© OpenStreetMap contributors',
         url='https://www.openstreetmap.org/copyright'),
]


def seed(apps, schema_editor):
    City = apps.get_model('accounts', 'City')
    CityLocation = apps.get_model('pharmacies', 'CityLocation')
    DataSource = apps.get_model('pharmacies', 'DataSource')
    for data in SOURCES:
        DataSource.objects.update_or_create(code=data['code'], defaults=data)
    for city in City.objects.all():
        centre = CITY_CENTRES.get(city.name)
        if centre:
            CityLocation.objects.update_or_create(city=city, defaults={
                'latitude': centre[0], 'longitude': centre[1]})


def unseed(apps, schema_editor):
    apps.get_model('pharmacies', 'CityLocation').objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('pharmacies', '0001_initial'),
        ('accounts', '0003_seed_countries_cities'),
    ]

    operations = [migrations.RunPython(seed, unseed)]
