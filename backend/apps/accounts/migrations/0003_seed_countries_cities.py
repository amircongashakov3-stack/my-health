"""Seed the reference list of countries and cities.

This is reference data (place names), not demo or medical data. More
countries/cities can be added later via the admin or a new migration.
"""

from django.db import migrations

COUNTRIES = {
    ('TJ', 'Tajikistan'): [
        ('Dushanbe', 'Asia/Dushanbe'), ('Khujand', 'Asia/Dushanbe'),
        ('Bokhtar', 'Asia/Dushanbe'), ('Kulob', 'Asia/Dushanbe'),
        ('Istaravshan', 'Asia/Dushanbe'), ('Khorog', 'Asia/Dushanbe'),
    ],
    ('UZ', 'Uzbekistan'): [
        ('Tashkent', 'Asia/Tashkent'), ('Samarkand', 'Asia/Samarkand'),
        ('Bukhara', 'Asia/Samarkand'), ('Namangan', 'Asia/Tashkent'),
        ('Andijan', 'Asia/Tashkent'), ('Fergana', 'Asia/Tashkent'),
    ],
    ('KZ', 'Kazakhstan'): [
        ('Almaty', 'Asia/Almaty'), ('Astana', 'Asia/Almaty'),
        ('Shymkent', 'Asia/Almaty'), ('Karaganda', 'Asia/Almaty'),
    ],
    ('KG', 'Kyrgyzstan'): [
        ('Bishkek', 'Asia/Bishkek'), ('Osh', 'Asia/Bishkek'),
    ],
    ('RU', 'Russia'): [
        ('Moscow', 'Europe/Moscow'), ('Saint Petersburg', 'Europe/Moscow'),
        ('Kazan', 'Europe/Moscow'), ('Novosibirsk', 'Asia/Novosibirsk'),
        ('Yekaterinburg', 'Asia/Yekaterinburg'),
    ],
    ('TR', 'Turkey'): [
        ('Istanbul', 'Europe/Istanbul'), ('Ankara', 'Europe/Istanbul'),
        ('Izmir', 'Europe/Istanbul'), ('Antalya', 'Europe/Istanbul'),
    ],
    ('AE', 'United Arab Emirates'): [
        ('Dubai', 'Asia/Dubai'), ('Abu Dhabi', 'Asia/Dubai'), ('Sharjah', 'Asia/Dubai'),
    ],
    ('DE', 'Germany'): [
        ('Berlin', 'Europe/Berlin'), ('Munich', 'Europe/Berlin'),
        ('Hamburg', 'Europe/Berlin'), ('Frankfurt', 'Europe/Berlin'),
    ],
    ('GB', 'United Kingdom'): [
        ('London', 'Europe/London'), ('Manchester', 'Europe/London'),
        ('Birmingham', 'Europe/London'), ('Edinburgh', 'Europe/London'),
    ],
    ('US', 'United States'): [
        ('New York', 'America/New_York'), ('Los Angeles', 'America/Los_Angeles'),
        ('Chicago', 'America/Chicago'), ('Houston', 'America/Chicago'),
        ('Miami', 'America/New_York'),
    ],
}


def seed(apps, schema_editor):
    Country = apps.get_model('accounts', 'Country')
    City = apps.get_model('accounts', 'City')
    for (code, name), cities in COUNTRIES.items():
        country, _ = Country.objects.get_or_create(code=code, defaults={'name': name})
        for city_name, tz in cities:
            City.objects.get_or_create(country=country, name=city_name,
                                       defaults={'timezone': tz})


def unseed(apps, schema_editor):
    Country = apps.get_model('accounts', 'Country')
    Country.objects.filter(code__in=[code for code, _ in COUNTRIES]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_user_profile_countries_cities'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
