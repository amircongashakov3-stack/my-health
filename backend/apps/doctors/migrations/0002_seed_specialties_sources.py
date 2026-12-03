"""Initial specialties (more can be added in the admin, no code change) and the
two provider data sources: DEMO (fictional) and manual registrations."""

from django.db import migrations

SPECIALTIES = [
    ('general-practitioner', 'General practitioner'), ('cardiologist', 'Cardiologist'),
    ('neurologist', 'Neurologist'), ('pediatrician', 'Pediatrician'), ('gynecologist', 'Gynecologist'),
    ('dermatologist', 'Dermatologist'), ('endocrinologist', 'Endocrinologist'),
    ('gastroenterologist', 'Gastroenterologist'), ('ophthalmologist', 'Ophthalmologist'), ('dentist', 'Dentist'),
    ('urologist', 'Urologist'), ('ent', 'ENT specialist'), ('orthopedist', 'Orthopedist'), ('surgeon', 'Surgeon'),
    ('pulmonologist', 'Pulmonologist'),
]


def seed(apps, schema_editor):
    Specialty = apps.get_model('doctors', 'Specialty')
    DataSource = apps.get_model('pharmacies', 'DataSource')
    for order, (code, name) in enumerate(SPECIALTIES):
        Specialty.objects.update_or_create(code=code, defaults={'name': name, 'sort_order': order * 10})
    DataSource.objects.update_or_create(code='demo-providers', defaults=dict(
        name='MY HEALTH DEMO doctors and clinics', kind='demo', provides_locations=True, provides_prices=True,
        license='Fictional sample data',
        attribution='DEMO — fictional doctors and clinics; not real healthcare professionals'))
    DataSource.objects.update_or_create(code='manual-providers', defaults=dict(
        name='Registered in MY HEALTH', kind='manual', provides_locations=True, provides_prices=True,
        license='', attribution='Entered by the provider or staff; verified only where marked'))


def unseed(apps, schema_editor):
    DataSource = apps.get_model('pharmacies', 'DataSource')
    DataSource.objects.filter(code__in=['demo-providers', 'manual-providers'], clinics__isnull=True,
                              doctors__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [('doctors', '0001_initial')]
    operations = [migrations.RunPython(seed, unseed)]
