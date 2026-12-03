"""Internal dictionaries of dosage forms and routes, and the DEMO medicine source.

The codes are MY HEALTH's own; ``external_codes`` stays empty until a mapping
to an external terminology has been checked."""

from django.db import migrations

DOSE_FORMS = [
    # code, name, category, legacy prescription form
    ('tablet', 'Tablet', 'oral_solid', 'tablet'),
    ('film-coated-tablet', 'Film-coated tablet', 'oral_solid', 'tablet'),
    ('chewable-tablet', 'Chewable tablet', 'oral_solid', 'tablet'),
    ('effervescent-tablet', 'Effervescent tablet', 'oral_solid', 'tablet'),
    ('capsule', 'Capsule', 'oral_solid', 'capsule'),
    ('oral-solution', 'Oral solution', 'oral_liquid', 'solution'),
    ('syrup', 'Syrup', 'oral_liquid', 'syrup'),
    ('oral-suspension', 'Oral suspension', 'oral_liquid', 'suspension'),
    ('powder-oral-suspension', 'Powder for oral suspension', 'oral_liquid', 'powder'),
    ('oral-drops', 'Oral drops', 'oral_liquid', 'drops'),
    ('injection-solution', 'Solution for injection', 'parenteral', 'injection'),
    ('powder-injection', 'Powder for solution for injection', 'parenteral', 'injection'),
    ('cream', 'Cream', 'topical', 'cream'),
    ('ointment', 'Ointment', 'topical', 'ointment'),
    ('gel', 'Gel', 'topical', 'gel'),
    ('eye-drops', 'Eye drops', 'eye_ear_nose', 'drops'),
    ('nasal-spray', 'Nasal spray', 'eye_ear_nose', 'spray'),
    ('inhalation-powder', 'Inhalation powder', 'inhalation', 'inhaler'),
    ('suppository', 'Suppository', 'rectal_vaginal', 'suppository'),
    ('transdermal-patch', 'Transdermal patch', 'transdermal', 'patch'),
]
ROUTES = [
    ('oral', 'Oral'), ('sublingual', 'Sublingual'), ('intravenous', 'Intravenous'),
    ('intramuscular', 'Intramuscular'), ('subcutaneous', 'Subcutaneous'), ('cutaneous', 'On the skin'),
    ('transdermal', 'Transdermal'), ('ocular', 'Eye'), ('nasal', 'Nasal'), ('inhalation', 'Inhalation'),
    ('rectal', 'Rectal'),
]


def seed(apps, schema_editor):
    DoseForm = apps.get_model('alternatives', 'DoseForm')
    Route = apps.get_model('alternatives', 'Route')
    DataSource = apps.get_model('pharmacies', 'DataSource')
    for code, name, category, legacy in DOSE_FORMS:
        DoseForm.objects.update_or_create(code=code, defaults={'name': name, 'category': category,
                                                               'legacy_form': legacy})
    for code, name in ROUTES:
        Route.objects.update_or_create(code=code, defaults={'name': name})
    DataSource.objects.update_or_create(code='demo-medicines', defaults=dict(
        name='MY HEALTH DEMO medicine catalogue', kind='demo', provides_locations=False,
        provides_prices=False, provides_availability=False, provides_quantity=False,
        provides_product_data=True, provides_rx_status=False,
        license='Fictional sample data',
        attribution='DEMO — fictional products for trying the app; not real medicines'))


def unseed(apps, schema_editor):
    apps.get_model('pharmacies', 'DataSource').objects.filter(code='demo-medicines', products__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('alternatives', '0001_initial'),
        ('pharmacies', '0003_catalogmedicine_product_datasource_jurisdiction_and_more'),
    ]
    operations = [migrations.RunPython(seed, unseed)]
