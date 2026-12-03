"""Stage 8 — Medicine Alternatives. Synthetic data only; no network."""

import datetime
import json
import os
import tempfile
from decimal import Decimal
from io import StringIO

from django.core import serializers
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import City, Country
from apps.core.models import AuditLog
from apps.medicines.models import InventoryAdjustment, Medication
from apps.pharmacies.models import CatalogMedicine, DataSource, Offer
from apps.pharmacies.sources import demo as pharmacy_demo
from apps.prescriptions.models import Prescription, PrescriptionItem
from apps.prescriptions.tests import make_user
from apps.reminders.models import DoseEvent, Notification, Schedule

from . import compare, safety, services, units
from .models import (ActiveIngredient, MedicineProduct, ProductIngredient, ProductLink, SavedComparison,
                     SourceSyncRun)
from .sources import demo
from .sources.base import ImportRefused, run_import

T0 = '2026-10-01T00:00:00+00:00'
T1 = '2026-10-15T00:00:00+00:00'
ATTRS = ('composition', 'strength', 'dose_form', 'route', 'release', 'rx_status', 'registration')


def registry(code='tj-registry', country='TJ', rx=True):
    return DataSource.objects.create(code=code, name=f'Synthetic test registry {code}', kind='registry',
                                     provides_locations=False, provides_product_data=True,
                                     provides_rx_status=rx, jurisdiction=Country.objects.get(code=country))


def line(ingredient, text, value, unit, den=None, den_unit=None, basis='as_listed'):
    return {'ingredient': ingredient, 'strength_text': text, 'numerator': {'value': value, 'unit': unit},
            'denominator': {'value': den or '1', 'unit': den_unit} if den_unit else None, 'basis': basis}


def product(pid, brand, lines, form='tablet', routes=('oral',), release='immediate', reg='TJ', rx='otc',
            status='active', verified=ATTRS, updated=T0, package=('20 tablets', '20', 'tablet'), extra_evidence=(),
            catalog_items=()):
    evidence = [{'attribute': a, 'value': f'{a} as published', 'status': 'verified', 'retrieved_at': updated}
                for a in verified]
    evidence += [{'attribute': a, 'value': v, 'status': s, 'retrieved_at': updated} for a, v, s in extra_evidence]
    return {'id': pid, 'brand_name': brand, 'updated_at': updated, 'status': status, 'dose_form': form,
            'routes': list(routes), 'release': release, 'registration_country': reg, 'prescription_status': rx,
            'package': {'text': package[0], 'quantity': package[1], 'unit': package[2]}, 'ingredients': lines,
            'evidence': evidence, 'catalog_items': list(catalog_items)}


INGREDIENTS = [
    {'id': 'para', 'name': 'Paracetamol', 'updated_at': T0, 'names': [{'name': 'Парацетамол', 'language': 'ru',
                                                                       'kind': 'local'}]},
    {'id': 'caff', 'name': 'Caffeine', 'updated_at': T0},
    {'id': 'aml', 'name': 'Amlodipine', 'updated_at': T0},
    {'id': 'aml-bes', 'name': 'Amlodipine besilate', 'moiety': 'aml', 'updated_at': T0},
    {'id': 'aml-mal', 'name': 'Amlodipine maleate', 'moiety': 'aml', 'updated_at': T0},
    {'id': 'val', 'name': 'Valsartan', 'updated_at': T0},
    {'id': 'vitd', 'name': 'Colecalciferol', 'updated_at': T0},
]


def load(source, products, snapshot='partial', ingredients=INGREDIENTS, dry_run=False, **extra):
    return run_import(source, {'snapshot': snapshot, 'ingredients': ingredients, 'products': products, **extra},
                      adapter='file_import', dry_run=dry_run)


def get(source, pid):
    return compare.with_details(MedicineProduct.objects.filter(source=source, external_id=pid)).get()


class Base(TestCase):
    def setUp(self):
        self.src = registry()

    def pair(self, a, b):
        run = load(self.src, [a, b])
        self.assertEqual(run.rejected, 0, run.errors)
        return compare.compare(get(self.src, a['id']), get(self.src, b['id']))


# ======================================================================
# Comparison dimensions
# ======================================================================

class ComparisonTests(Base):
    P500 = [line('para', '500 mg', '500', 'mg')]

    def test_all_same_and_verified_is_matching(self):
        c = self.pair(product('a', 'A', self.P500), product('b', 'B', self.P500, package=('10 tablets', '10', 'tablet')))
        self.assertEqual(c.group, 'matching')                    # package size is not part of the comparison
        self.assertEqual(c.differences, [])

    def test_exact_unit_conversion_and_decimal_precision(self):
        c = self.pair(product('a', 'A', self.P500), product('b', 'B', [line('para', '0.5 g', '0.5', 'g')]))
        self.assertEqual(c.dim('strength').status, 'same')
        c = self.pair(product('c', 'C', [line('para', '33.3 mg', '33.3', 'mg')]),
                      product('d', 'D', [line('para', '33.30 mg', '33.30', 'mg')]))
        self.assertEqual(c.dim('strength').status, 'same')
        c = self.pair(product('e', 'E', [line('para', '33.3 mg', '33.3', 'mg')]),
                      product('f', 'F', [line('para', '33.31 mg', '33.31', 'mg')]))
        self.assertEqual((c.dim('strength').status, c.group), ('different', 'different_strength'))
        self.assertEqual(units.to_base(Decimal('25'), 'µg')[0], Decimal('0.025'))

    def test_concentrations_compared_only_when_compatible(self):
        syrup = dict(form='syrup', package=('100 ml', '100', 'ml'))
        c = self.pair(product('a', 'A', [line('para', '120 mg/5 ml', '120', 'mg', '5', 'ml')], **syrup),
                      product('b', 'B', [line('para', '24 mg/ml', '24', 'mg', '1', 'ml')], **syrup))
        self.assertEqual(c.dim('strength').status, 'same')
        c = self.pair(product('c', 'C', [line('para', '120 mg/5 ml', '120', 'mg', '5', 'ml')], **syrup),
                      product('d', 'D', [line('para', '25 mg/ml', '25', 'mg', '1', 'ml')], **syrup))
        self.assertEqual(c.dim('strength').status, 'different')
        c = self.pair(product('e', 'E', [line('para', '10 mg/ml', '10', 'mg', '1', 'ml')], form='gel'),
                      product('f', 'F', [line('para', '10 mg/g', '10', 'mg', '1', 'g')], form='gel'))
        self.assertEqual(c.dim('strength').status, 'not_comparable')

    def test_strength_per_tablet_never_compared_with_concentration(self):
        c = self.pair(product('a', 'A', self.P500), product('b', 'B', [line('para', '500 mg/ml', '500', 'mg', '1', 'ml')]))
        self.assertEqual(c.dim('strength').status, 'not_comparable')
        self.assertIn('per millilitre', c.dim('strength').note)
        self.assertEqual(c.group, 'insufficient')

    def test_iu_is_never_converted_to_mass(self):
        c = self.pair(product('a', 'A', [line('vitd', '1000 IU', '1000', 'IU')]),
                      product('b', 'B', [line('vitd', '25 µg', '25', 'µg')]))
        self.assertEqual(c.dim('strength').status, 'not_comparable')
        self.assertNotEqual(c.group, 'matching')

    def test_salt_versus_active_moiety(self):
        bes = [line('aml-bes', '5 mg (as amlodipine)', '5', 'mg', basis='as_moiety')]
        mal = [line('aml-mal', '5 mg (as amlodipine)', '5', 'mg', basis='as_moiety')]
        c = self.pair(product('a', 'A', bes, rx='rx'), product('b', 'B', mal, rx='rx'))
        self.assertEqual((c.dim('composition').status, c.dim('salt').status), ('same', 'different'))
        self.assertEqual(c.dim('strength').status, 'same')       # both expressed as the moiety
        self.assertEqual(c.group, 'different_salt')              # never "matching"

    def test_strength_basis(self):
        c = self.pair(product('a', 'A', [line('aml-bes', '6.94 mg', '6.94', 'mg', basis='as_listed')]),
                      product('b', 'B', [line('aml-mal', '6.42 mg', '6.42', 'mg', basis='as_listed')]))
        self.assertEqual(c.dim('strength').status, 'not_comparable')   # strengths of different salts
        c = self.pair(product('c', 'C', [line('aml-bes', '5 mg', '5', 'mg', basis='unknown')]),
                      product('d', 'D', [line('aml-bes', '5 mg', '5', 'mg', basis='unknown')]))
        self.assertEqual((c.dim('strength').status, c.group), ('unknown', 'insufficient'))
        c = self.pair(product('e', 'E', [line('aml-bes', '5 mg', '5', 'mg', basis='as_moiety')]),
                      product('f', 'F', [line('aml-bes', '5 mg', '5', 'mg', basis='as_listed')]))
        self.assertEqual(c.dim('strength').status, 'not_comparable')

    def test_multiple_ingredients_order_independent(self):
        a = [line('aml-bes', '5 mg', '5', 'mg', basis='as_moiety'), line('val', '160 mg', '160', 'mg')]
        c = self.pair(product('a', 'A', a, rx='rx'), product('b', 'B', list(reversed(a)), rx='rx'))
        self.assertEqual(c.group, 'matching')

    def test_duplicate_ingredient_lines_are_kept_and_never_match(self):
        dup = [line('para', '500 mg', '500', 'mg'), line('para', '500 mg', '500', 'mg')]
        c = self.pair(product('a', 'A', self.P500), product('b', 'B', dup))
        self.assertEqual(ProductIngredient.objects.filter(product__external_id='b').count(), 2)   # not merged
        self.assertEqual((c.dim('composition').status, c.group), ('unknown', 'insufficient'))
        self.assertIn('more than once', c.dim('composition').note)

    def test_different_composition_is_never_a_candidate(self):
        load(self.src, [product('a', 'A', self.P500),
                        product('b', 'B', self.P500 + [line('caff', '65 mg', '65', 'mg')])])
        result = compare.matches(get(self.src, 'a'))
        self.assertEqual(result['count'], 0)
        self.assertEqual(compare.compare(get(self.src, 'a'), get(self.src, 'b')).group, 'other_composition')

    def test_form_route_release_differences(self):
        self.assertEqual(self.pair(product('a', 'A', self.P500),
                                   product('b', 'B', self.P500, form='capsule')).group, 'different_form')
        self.assertEqual(self.pair(product('c', 'C', self.P500),
                                   product('d', 'D', self.P500, routes=('rectal',))).group, 'different_route')
        self.assertEqual(self.pair(product('e', 'E', self.P500),
                                   product('f', 'F', self.P500, release='extended')).group, 'different_release')

    def test_unknown_release_is_not_immediate(self):
        c = self.pair(product('a', 'A', self.P500), product('b', 'B', self.P500, release='unknown'))
        self.assertEqual((c.dim('release').status, c.group), ('unknown', 'insufficient'))

    def test_missing_form_or_route_never_matches(self):
        c = self.pair(product('a', 'A', self.P500), product('b', 'B', self.P500, form=None, routes=()))
        self.assertEqual((c.dim('dose_form').status, c.dim('route').status), ('unknown', 'unknown'))
        self.assertEqual(c.group, 'insufficient')

    def test_unverified_attribute_prevents_matching(self):
        c = self.pair(product('a', 'A', self.P500),
                      product('b', 'B', self.P500, verified=[a for a in ATTRS if a != 'release']))
        self.assertEqual(compare.attribute_status(get(self.src, 'b'), 'release'), 'unverified')
        self.assertEqual(c.group, 'insufficient')

    def test_conflicting_evidence_prevents_matching(self):
        c = self.pair(product('a', 'A', self.P500),
                      product('b', 'B', self.P500, extra_evidence=[('release', 'modified-release tablet', 'unverified')]))
        self.assertEqual(compare.attribute_status(get(self.src, 'b'), 'release'), 'conflicting')
        self.assertEqual((c.dim('verification').status, c.group), ('conflicting', 'insufficient'))

    def test_registration_country(self):
        kz = registry('kz-registry', 'KZ')
        load(kz, [product('k', 'K', [line('para', '500 mg', '500', 'mg')], reg='KZ')],
             ingredients=[{'id': 'para', 'name': 'Paracetamol', 'updated_at': T0}])
        load(self.src, [product('a', 'A', self.P500)])
        # Different sources' ingredients are different records: no cross-source candidates by accident.
        self.assertEqual(compare.matches(get(self.src, 'a'))['count'], 0)
        c = self.pair(product('b', 'B', self.P500), product('c', 'C', self.P500, reg='KZ'))
        self.assertEqual(c.group, 'different_registration')

    def test_inactive_and_withdrawn_excluded_from_matches(self):
        load(self.src, [product('a', 'A', self.P500), product('b', 'B', self.P500, status='withdrawn'),
                        product('c', 'C', self.P500, status='inactive'), product('d', 'D', self.P500)])
        names = [c.product.brand_name for g in compare.matches(get(self.src, 'a'))['groups'] for c in g['items']]
        self.assertEqual(names, ['D'])

    def test_groups_ordered_by_name_never_by_price(self):
        load(self.src, [product('ref', 'Ref', self.P500), product('z', 'Zeta', self.P500),
                        product('m', 'Mu', self.P500), product('s', 'Strong', [line('para', '1000 mg', '1000', 'mg')])])
        groups = compare.matches(get(self.src, 'ref'))['groups']
        self.assertEqual([g['key'] for g in groups], ['matching', 'different_strength'])
        self.assertEqual([c.product.brand_name for c in groups[0]['items']], ['Mu', 'Zeta'])


class PrescriptionStatusTests(Base):
    def test_rx_status_verified_only_for_registration_country(self):
        load(self.src, [product('a', 'A', [line('para', '500 mg', '500', 'mg')], rx='rx')])
        p = get(self.src, 'a')
        self.assertEqual(compare.prescription_status(p)['state'], 'verified')
        kz = Country.objects.get(code='KZ')
        note = compare.prescription_status(p, kz)['note']
        self.assertIn('Tajikistan', note)
        other = registry('kz-src', 'KZ')
        load(other, [product('b', 'B', [line('para', '500 mg', '500', 'mg')], rx='rx', reg='TJ')],
             ingredients=[{'id': 'para', 'name': 'Paracetamol', 'updated_at': T0}])
        # A Kazakh source cannot verify the status of a product registered in Tajikistan.
        self.assertEqual(compare.prescription_status(get(other, 'b'))['state'], 'unverified')

    def test_missing_rx_status_stays_unknown(self):
        load(self.src, [product('a', 'A', [line('para', '500 mg', '500', 'mg')], rx='unknown')])
        status = compare.prescription_status(get(self.src, 'a'))
        self.assertEqual((status['state'], status['value']), ('missing', None))

    def test_source_without_rx_capability_cannot_import_rx(self):
        plain = registry('no-rx', rx=False)
        run = load(plain, [product('a', 'A', [line('para', '500 mg', '500', 'mg')], rx='rx')])
        self.assertEqual(run.rejected, 1)


# ======================================================================
# DEMO isolation
# ======================================================================

class DemoTests(TestCase):
    def setUp(self):
        self.run = demo.load()

    def test_demo_catalogue_size_and_idempotency(self):
        self.assertEqual(self.run.rejected, 0, self.run.errors)
        count = MedicineProduct.objects.count()
        self.assertTrue(40 <= count <= 60, count)
        again = demo.load()
        self.assertEqual((again.created, again.updated, again.unchanged), (0, 0, self.run.created))
        self.assertEqual(MedicineProduct.objects.count(), count)

    def test_demo_never_verified(self):
        for p in compare.with_details(MedicineProduct.objects.all()):
            self.assertTrue(p.is_demo)
            for attribute in ATTRS:
                self.assertNotEqual(compare.attribute_status(p, attribute), 'verified')
        ref = compare.with_details(MedicineProduct.objects.filter(external_id='para-500-tab')).get()
        groups = [g['key'] for g in compare.matches(ref)['groups']]
        self.assertIn('matching_demo', groups)
        self.assertNotIn('matching', groups)
        source = DataSource.objects.get(code='demo-medicines')
        run = run_import(source, {'products': [product('x', 'X', [line('paracetamol', '1 mg', '1', 'mg')])]},
                         adapter='demo')
        self.assertEqual(run.rejected, 1)                       # "verified" evidence refused for DEMO

    def test_demo_and_real_are_never_mixed(self):
        real = registry()
        load(real, [product('a', 'A', [line('para', '500 mg', '500', 'mg')])])
        demo_p = compare.with_details(MedicineProduct.objects.filter(external_id='para-500-tab')).get()
        self.assertTrue(all(c.product.is_demo for g in compare.matches(demo_p)['groups'] for c in g['items']))
        with self.assertRaises(services.CompareError):
            services.side_by_side([demo_p.pk, get(real, 'a').pk])
        with self.assertRaises(ImportRefused):
            run_import(real, {}, adapter='demo')
        with self.assertRaises(ImportRefused):
            run_import(DataSource.objects.get(code='demo-medicines'), {}, adapter='file_import')
        with self.assertRaises(ImportRefused):
            run_import(real, {'catalog_source': 'demo'}, adapter='file_import')

    def test_catalogue_links_use_explicit_ids_only(self):
        city = City.objects.get(name='Dushanbe')
        pharmacy_demo.load_city(city)
        CatalogMedicine.objects.create(source=DataSource.objects.get(code='demo'), external_id='para-500-tab-copy',
                                       name='Paracetamol', active_ingredient='Paracetamol', strength='500 mg',
                                       form='tablet')
        demo.load()                         # unchanged products still (re)link their explicit ids
        linked = CatalogMedicine.objects.filter(product__isnull=False)
        self.assertEqual(linked.count(), 14)
        self.assertFalse(CatalogMedicine.objects.get(external_id='para-500-tab-copy').product_id)
        self.assertEqual(CatalogMedicine.objects.get(external_id='para-500-tab').product.external_id, 'para-500-tab')

    def test_demo_contains_required_variety(self):
        p = {x.external_id: x for x in compare.with_details(MedicineProduct.objects.all())}
        self.assertEqual(p['para-500-withdrawn'].status, 'withdrawn')
        self.assertEqual(p['nif-10-inactive'].status, 'inactive')
        self.assertIsNone(p['ibu-incomplete'].dose_form)
        self.assertEqual(len(p['amoxclav-dup'].ingredients.all()), 3)
        self.assertEqual(compare.attribute_status(p['ome-20-conflict'], 'release'), 'conflicting')
        self.assertTrue(p['aml-5-tab'].ingredients.all()[0].ingredient.is_salt)
        self.assertEqual(len({x.package_text for x in p.values()}) > 10, True)
        self.assertTrue(any(x.release == 'extended' for x in p.values()))
        self.assertTrue(any(x.registration_country and x.registration_country.code == 'KZ' for x in p.values()))
        for x in p.values():
            self.assertTrue(x.manufacturer is None or '(fictional)' in x.manufacturer.name)


# ======================================================================
# Import safety
# ======================================================================

class ImportTests(Base):
    P = [line('para', '500 mg', '500', 'mg')]

    def test_validation_rejects_bad_records_individually(self):
        bad = [
            product('u', 'Bad unit', [line('para', '5 spoons', '5', 'spoon')]),
            product('n1', 'Comma', [line('para', '1,5 mg', '1,5', 'mg')]),
            product('n2', 'Negative', [line('para', '-5 mg', '-5', 'mg')]),
            product('n3', 'Exponent', [line('para', '1e3 mg', '1e3', 'mg')]),
            product('n4', 'Number type', [line('para', '5 mg', 5.5, 'mg')]),
            product('f', 'Form', self.P, form='potion'),
            product('r', 'Route', self.P, routes=('teleport',)),
            product('c', 'Country', self.P, reg='XX'),
            product('i', 'Ingredient', [line('unknown-substance', '5 mg', '5', 'mg')]),
            {**product('d', 'Date', self.P), 'updated_at': 'yesterday'},
            {**product('s', 'Status', self.P), 'status': 'maybe'},
            product('ok', 'Valid one', self.P),
        ]
        run = load(self.src, bad)
        self.assertEqual(run.rejected, 11)
        self.assertEqual(list(MedicineProduct.objects.values_list('external_id', flat=True)), ['ok'])
        self.assertTrue(all('record' in e and 'problem' in e for e in run.errors))

    def test_idempotent_and_older_never_overwrites_newer(self):
        load(self.src, [product('a', 'Name v1', self.P, updated=T1)])
        run = load(self.src, [product('a', 'Name v1', self.P, updated=T1)])
        self.assertEqual((run.created, run.updated, run.unchanged), (0, 0, 8))
        run = load(self.src, [product('a', 'Older name', self.P, updated=T0)])
        self.assertEqual(run.skipped_older, 1)
        self.assertEqual(get(self.src, 'a').brand_name, 'Name v1')
        load(self.src, [product('a', 'Name v2', self.P, updated='2026-11-01T00:00:00+00:00')])
        self.assertEqual(get(self.src, 'a').brand_name, 'Name v2')

    def test_dry_run_saves_nothing_but_records_the_run(self):
        run = load(self.src, [product('a', 'A', self.P)], dry_run=True)
        self.assertEqual((run.result, run.dry_run, run.created), ('validated', True, 8))
        self.assertFalse(MedicineProduct.objects.exists())
        self.assertFalse(ActiveIngredient.objects.exists())
        self.assertEqual(SourceSyncRun.objects.count(), 1)

    def test_partial_import_never_deactivates_complete_snapshot_does(self):
        load(self.src, [product('a', 'A', self.P), product('b', 'B', self.P)])
        load(self.src, [product('a', 'A', self.P, updated=T1)], snapshot='partial')
        self.assertEqual(get(self.src, 'b').status, 'active')
        user = make_user()
        med = Medication.objects.create(user=user, name='Paracetamol', start_date=datetime.date(2026, 1, 1))
        link = services.create_link(user, get(self.src, 'b'), medication=med, confirm=True)
        run = load(self.src, [product('a', 'A', self.P, updated=T1)], snapshot='complete')
        self.assertEqual(run.deactivated, 1)
        self.assertEqual(get(self.src, 'b').status, 'inactive')   # deactivated, not deleted
        link.refresh_from_db()
        self.assertTrue(link.needs_reconfirmation)                 # user record kept, with a warning
        self.assertTrue(Medication.objects.filter(pk=med.pk).exists())

    def test_file_import_and_command(self):
        payload = {'snapshot': 'partial', 'ingredients': INGREDIENTS, 'products': [product('a', 'A', self.P)]}
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'data.json')
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(payload, fh)
            out = StringIO()
            call_command('import_medicines', '--source', self.src.code, '--file', path, '--dry-run', stdout=out)
            self.assertIn('Dry run', out.getvalue())
            self.assertFalse(MedicineProduct.objects.exists())
            call_command('import_medicines', '--source', self.src.code, '--file', path, stdout=StringIO())
            self.assertTrue(MedicineProduct.objects.exists())
            bad = os.path.join(folder, 'bad.json')
            with open(bad, 'w') as fh:
                fh.write('{not json')
            from django.core.management.base import CommandError
            with self.assertRaises(CommandError):
                call_command('import_medicines', '--source', self.src.code, '--file', bad, stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command('import_medicines', '--source', 'demo-medicines', '--file', path, stdout=StringIO())

    def test_demo_loader_command(self):
        out = StringIO()
        call_command('load_demo_medicines', '--dry-run', stdout=out)
        self.assertIn('Dry run', out.getvalue())
        self.assertFalse(MedicineProduct.objects.exists())


# ======================================================================
# Personal data: links, saved comparisons, isolation, no side effects
# ======================================================================

def snapshot_personal(user):
    data = []
    for model in (Medication, Prescription, PrescriptionItem, Schedule, DoseEvent, Notification, InventoryAdjustment):
        data.append(serializers.serialize('json', model.objects.all().order_by('pk')))
    return data


class PersonalTests(Base):
    def setUp(self):
        super().setUp()
        load(self.src, [product('a', 'Alpha', [line('para', '500 mg', '500', 'mg')]),
                        product('b', 'Beta', [line('para', '500 mg', '500', 'mg')]),
                        product('c', 'Gamma', [line('para', '1000 mg', '1000', 'mg')]),
                        product('d', 'Delta', [line('para', '500 mg', '500', 'mg')]),
                        product('e', 'Epsilon', [line('para', '500 mg', '500', 'mg')])])
        self.user = make_user()
        self.other = make_user('other@example.test')
        self.med = Medication.objects.create(user=self.user, name='Paracetamol', strength='500 mg', form='tablet',
                                             start_date=datetime.date(2026, 1, 1), stock_quantity=Decimal('20'))
        self.schedule = Schedule.objects.create(medication=self.med, time_of_day=datetime.time(8, 0),
                                                dose_amount=Decimal('1'))
        DoseEvent.objects.create(user=self.user, medication=self.med, schedule=self.schedule,
                                 local_date=datetime.date(2026, 1, 2), dose_amount=Decimal('1'),
                                 scheduled_for=timezone.now())
        rx = Prescription.objects.create(user=self.user, status=Prescription.Status.CONFIRMED,
                                         confirmed_at=timezone.now())
        self.item = PrescriptionItem.objects.create(prescription=rx, medicine_name='Paracetamol', strength='500 mg',
                                                    instructions='as written', verified=True)
        draft = Prescription.objects.create(user=self.user)
        self.draft_item = PrescriptionItem.objects.create(prescription=draft, medicine_name='Paracetamol', verified=True)
        self.a = get(self.src, 'a')
        self.client.force_login(self.user)

    def test_link_requires_confirmation_and_ownership(self):
        with self.assertRaises(services.LinkError):
            services.create_link(self.user, self.a, medication=self.med, confirm=False)
        with self.assertRaises(services.LinkError):
            services.create_link(self.other, self.a, medication=self.med, confirm=True)
        with self.assertRaises(services.LinkError):
            services.create_link(self.user, self.a, item=self.draft_item, confirm=True)
        link = services.create_link(self.user, self.a, item=self.item, confirm=True)
        self.assertEqual(link.prescription_item_id, self.item.pk)
        # Web: without the confirmation box nothing is created; other user's medication → 404.
        url = reverse('alternatives:link')
        self.client.post(url, {'medication': self.med.pk, 'product': self.a.pk})
        self.assertFalse(ProductLink.objects.filter(medication=self.med).exists())
        self.client.post(url, {'medication': self.med.pk, 'product': self.a.pk, 'confirm': 'yes'})
        self.assertTrue(ProductLink.objects.filter(medication=self.med).exists())
        self.assertEqual(self.client.get(url, {'item': self.draft_item.pk}).status_code, 404)
        other_med = Medication.objects.create(user=self.other, name='X', start_date=datetime.date(2026, 1, 1))
        self.assertEqual(self.client.get(url, {'medication': other_med.pk}).status_code, 404)

    def test_inactive_product_cannot_be_linked(self):
        MedicineProduct.objects.filter(pk=self.a.pk).update(status='withdrawn')
        with self.assertRaises(services.LinkError):
            services.create_link(self.user, get(self.src, 'a'), medication=self.med, confirm=True)

    def test_changed_product_needs_reconfirmation(self):
        link = services.create_link(self.user, self.a, medication=self.med, confirm=True)
        self.assertFalse(link.needs_reconfirmation)
        load(self.src, [product('a', 'Alpha', [line('para', '500 mg', '500', 'mg')], release='extended', updated=T1)])
        link.refresh_from_db()
        self.assertTrue(link.needs_reconfirmation)
        self.assertContains(self.client.get(reverse('alternatives:dashboard')), 'characteristics changed')
        self.client.post(reverse('alternatives:link_reconfirm', args=[link.pk]))
        link.refresh_from_db()
        self.assertFalse(link.needs_reconfirmation)

    def test_module_never_modifies_medicines_prescriptions_or_reminders(self):
        before = snapshot_personal(self.user)
        c = self.client
        c.get(reverse('alternatives:dashboard'))
        c.get(reverse('alternatives:search'), {'q': 'paracetamol'})
        c.get(reverse('alternatives:product', args=[self.a.pk]))
        c.get(reverse('alternatives:matches', args=[self.a.pk]))
        c.get(reverse('alternatives:offers', args=[self.a.pk]))
        c.post(reverse('alternatives:link'), {'medication': self.med.pk, 'product': self.a.pk, 'confirm': 'yes'})
        c.post(reverse('alternatives:link'), {'item': self.item.pk, 'product': self.a.pk, 'confirm': 'yes'})
        link = ProductLink.objects.first()
        c.post(reverse('alternatives:link_reconfirm', args=[link.pk]))
        c.post(reverse('alternatives:compare_save'), {'ids': f'{self.a.pk},{get(self.src, "b").pk}'})
        c.post(reverse('alternatives:link_delete', args=[link.pk]))
        load(self.src, [product('a', 'Alpha', [line('para', '500 mg', '500', 'mg')], updated=T1)], snapshot='complete')
        self.assertEqual(snapshot_personal(self.user), before)

    def test_saved_comparisons(self):
        ids = [get(self.src, x).pk for x in 'abcd']
        saved = services.save_comparison(self.user, ids, 'Mine')
        self.assertEqual(saved.ordered_products()[0].brand_name, 'Alpha')
        with self.assertRaises(services.CompareError):
            services.parse_ids(','.join(str(i) for i in ids + [get(self.src, 'e').pk]))
        self.assertEqual(services.parse_ids(f'{ids[0]},{ids[0]},{ids[1]}'), ids[:2])    # distinct
        with self.assertRaises(services.CompareError):
            services.parse_ids(str(ids[0]))
        self.assertEqual(self.client.get(reverse('alternatives:saved_detail', args=[saved.pk])).status_code, 200)
        load(self.src, [product('b', 'Beta', [line('para', '500 mg', '500', 'mg')], form='capsule', updated=T1)])
        self.assertEqual([p.brand_name for p in saved.changed_products()], ['Beta'])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('alternatives:saved_detail', args=[saved.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('alternatives:saved_delete', args=[saved.pk])).status_code, 404)
        self.assertTrue(SavedComparison.objects.filter(pk=saved.pk).exists())

    def test_account_deletion_removes_personal_data_only(self):
        services.create_link(self.user, self.a, medication=self.med, confirm=True)
        services.save_comparison(self.user, [self.a.pk, get(self.src, 'b').pk])
        self.user.delete()
        self.assertFalse(ProductLink.objects.exists())
        self.assertFalse(SavedComparison.objects.exists())
        self.assertEqual(MedicineProduct.objects.count(), 5)

    def test_audit_log_has_no_medicine_names(self):
        services.create_link(self.user, self.a, medication=self.med, confirm=True)
        services.save_comparison(self.user, [self.a.pk, get(self.src, 'b').pk], 'Paracetamol compare')
        dumped = json.dumps(list(AuditLog.objects.values('metadata')))
        for secret in ('Paracetamol', 'Alpha', '500'):
            self.assertNotIn(secret, dumped)


# ======================================================================
# Pharmacy offers and city restriction
# ======================================================================

class OfferTests(TestCase):
    def setUp(self):
        self.dushanbe = City.objects.get(name='Dushanbe')
        self.almaty = City.objects.get(name='Almaty')
        pharmacy_demo.load_city(self.dushanbe)
        pharmacy_demo.load_city(self.almaty)
        demo.load()
        self.product = MedicineProduct.objects.get(external_id='para-500-tab')
        self.user = make_user()
        self.user.city = self.dushanbe
        self.user.save()

    def test_offers_only_in_the_users_city(self):
        offers = services.offers(self.user, self.product)
        self.assertTrue(offers)
        self.assertEqual({o.pharmacy.city_id for o in offers}, {self.dushanbe.pk})
        self.assertEqual({o.currency for o in offers}, {'TJS'})          # no conversion
        self.assertTrue(all(o.is_demo for o in offers))

    def test_no_city(self):
        self.user.city = None
        self.user.save()
        self.client.force_login(self.user)
        page = self.client.get(reverse('alternatives:offers', args=[self.product.pk]))
        self.assertContains(page, 'Choose your city')
        api = APIClient()
        api.force_authenticate(self.user)
        self.assertEqual(api.get(f'/api/v1/medicine-products/{self.product.pk}/offers/').status_code, 400)

    def test_city_parameter_is_ignored(self):
        api = APIClient()
        api.force_authenticate(self.user)
        data = api.get(f'/api/v1/medicine-products/{self.product.pk}/offers/', {'city': self.almaty.pk}).json()
        self.assertEqual(data['city'], 'Dushanbe')
        self.assertTrue(all(o['is_demo'] for o in data['offers']))

    def test_prices_never_change_grouping(self):
        ref = compare.with_details(MedicineProduct.objects.filter(external_id='para-500-tab')).get()
        before = [(g['key'], [c.product.pk for c in g['items']]) for g in compare.matches(ref)['groups']]
        Offer.objects.update(price=Decimal('0.01'))
        after = [(g['key'], [c.product.pk for c in g['items']]) for g in compare.matches(ref)['groups']]
        self.assertEqual(before, after)


# ======================================================================
# Web pages and safety wording
# ======================================================================

MISLEADING = ('best replacement', 'safe substitute', 'recommended alternative', 'is interchangeable',
              'are interchangeable', 'therapeutically equivalent to', 'switch to this')


class PageTests(TestCase):
    def setUp(self):
        demo.load()
        self.user = make_user()
        self.client.force_login(self.user)
        self.p = MedicineProduct.objects.get(external_id='para-500-tab')
        self.q = MedicineProduct.objects.get(external_id='para-500-tab-b')

    def pages(self):
        return [reverse('alternatives:dashboard'), reverse('alternatives:search') + '?q=paracetamol',
                reverse('alternatives:product', args=[self.p.pk]), reverse('alternatives:matches', args=[self.p.pk]),
                reverse('alternatives:offers', args=[self.p.pk]),
                reverse('alternatives:compare') + f'?ids={self.p.pk}&ids={self.q.pk}',
                reverse('alternatives:saved'), reverse('alternatives:sources')]

    def test_pages_render_with_safety_notices_and_no_misleading_labels(self):
        for url in self.pages():
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            text = response.content.decode().casefold()
            for phrase in MISLEADING:
                self.assertNotIn(phrase, text, (url, phrase))
        for url in self.pages()[3], self.pages()[5]:
            page = self.client.get(url).content.decode()
            self.assertIn(safety.NOTICES['not_equivalence']['en'], page)
            self.assertIn(safety.NOTICES['not_equivalence']['ru'], page)
            self.assertIn(safety.NOTICES['substitution']['ru'], page)
            self.assertIn('DEMO', page)

    def test_matches_page_meaning(self):
        page = self.client.get(reverse('alternatives:matches', args=[self.p.pk])).content.decode()
        self.assertIn('Same characteristics in DEMO data (not verified)', page)
        self.assertIn('Different strength or concentration', page)
        self.assertNotIn('Testaro Paracetamol 500', page)          # withdrawn
        self.assertNotIn('Paracetamol + Caffeine', page)           # different composition
        self.assertNotIn('id="g-matching"', page)                    # DEMO can never reach that group
        self.assertIn('id="g-matching_demo"', page)

    def test_search_by_brand_inn_synonym_and_multiple_ingredients(self):
        search = lambda **q: [p.external_id for p in services.search(q)[1]]
        self.assertIn('para-500-tab', search(q='Demora Paracetamol'))
        self.assertIn('para-500-tab', search(q='парацетамол'))      # Russian name, Cyrillic case-folding
        self.assertIn('para-500-tab', search(q='ACETAMINOPHEN'))
        self.assertEqual(sorted(search(q='amlodipine + valsartan')), ['aml-val'])
        self.assertIn('aml-5-maleate', search(q='amlodipine'))      # found through the moiety
        self.assertEqual(set(search(q='paracetamol', strength='0.5 g', form='tablet')),
                         set(search(q='paracetamol', strength='500 mg', form='tablet')))
        self.assertIn('para-500-tab-c', search(q='paracetamol', strength='500 mg'))   # printed as 0.5 g
        self.assertNotIn('para-500-withdrawn', search(q='paracetamol'))
        self.assertIn('para-500-withdrawn', search(q='paracetamol', include_inactive='on'))
        self.assertEqual(search(q='paracetamol', rx_status='otc'), [])   # DEMO status is never verified

    def test_invalid_filters_and_compare_limits(self):
        response = self.client.get(reverse('alternatives:search'), {'form': 'potion', 'strength': '5 spoons'})
        self.assertContains(response, 'Write a strength like')
        ids = list(MedicineProduct.objects.values_list('pk', flat=True)[:5])
        response = self.client.get(reverse('alternatives:compare'), {'ids': ids})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'At most 4', status_code=400)

    def test_integration_links(self):
        med = Medication.objects.create(user=self.user, name='Paracetamol', start_date=datetime.date(2026, 1, 1))
        self.assertContains(self.client.get(reverse('medicines:detail', args=[med.pk])),
                            f'/app/alternatives/link/?medication={med.pk}')
        rx = Prescription.objects.create(user=self.user, status='confirmed', confirmed_at=timezone.now())
        item = PrescriptionItem.objects.create(prescription=rx, medicine_name='Paracetamol', verified=True)
        self.assertContains(self.client.get(reverse('prescriptions:detail', args=[rx.pk])), f'?item={item.pk}')
        draft = Prescription.objects.create(user=self.user)
        draft_item = PrescriptionItem.objects.create(prescription=draft, medicine_name='Paracetamol', verified=True)
        page = self.client.get(reverse('prescriptions:detail', args=[draft.pk]), follow=True)
        self.assertNotContains(page, f'/app/alternatives/link/?item={draft_item.pk}')
        self.assertEqual(self.client.get(reverse('alternatives:link'), {'item': draft_item.pk}).status_code, 404)
        link_page = self.client.get(reverse('alternatives:link'), {'medication': med.pk})
        self.assertContains(link_page, 'Demora Paracetamol 500')
        self.assertContains(link_page, safety.NOTICES['informational_link']['en'])

    def test_login_and_csrf(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('alternatives:dashboard')).status_code, 302)
        user = self.user
        client = self.client_class(enforce_csrf_checks=True)
        client.force_login(user)
        self.assertEqual(client.post(reverse('alternatives:compare_save'), {'ids': f'{self.p.pk},{self.q.pk}'}).status_code, 403)


# ======================================================================
# REST API
# ======================================================================

class APITests(TestCase):
    def setUp(self):
        demo.load()
        self.user = make_user()
        self.other = make_user('other@example.test')
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.p = MedicineProduct.objects.get(external_id='para-500-tab')
        self.q = MedicineProduct.objects.get(external_id='para-500-tab-b')

    def test_search_detail_and_pagination(self):
        data = self.api.get('/api/v1/medicine-products/', {'q': 'paracetamol'}).json()
        self.assertEqual(set(data), {'count', 'next', 'previous', 'results'})
        self.assertTrue(all(r['is_demo'] for r in data['results']))
        self.assertEqual(self.api.get('/api/v1/medicine-products/', {'release': 'sometimes'}).status_code, 400)
        detail = self.api.get(f'/api/v1/medicine-products/{self.p.pk}/').json()
        self.assertEqual(detail['source']['is_demo'], True)
        self.assertEqual(detail['prescription_status']['state'], 'demo')
        self.assertTrue(all(c['verification'] != 'verified' for c in detail['characteristics']))
        self.assertTrue(detail['notices'])

    def test_matches_and_compare_carry_notices(self):
        data = self.api.get(f'/api/v1/medicine-products/{self.p.pk}/matches/').json()
        self.assertEqual({n['key'] for n in data['notices']} >= set(safety.COMPARISON), True)
        self.assertIn('never by suitability or price', data['ordering'])
        data = self.api.get('/api/v1/medicine-products/compare/', {'ids': f'{self.p.pk},{self.q.pk}'}).json()
        self.assertEqual(len(data['products']), 2)
        self.assertTrue(data['notices'])
        ids = ','.join(str(i) for i in MedicineProduct.objects.values_list('pk', flat=True)[:5])
        self.assertEqual(self.api.get('/api/v1/medicine-products/compare/', {'ids': ids}).status_code, 400)

    def test_ingredients_and_sources(self):
        data = self.api.get('/api/v1/active-ingredients/', {'q': 'амлодипин'}).json()
        self.assertEqual([r['name'] for r in data['results']], ['Amlodipine'])
        moiety = data['results'][0]['id']
        products = self.api.get(f'/api/v1/active-ingredients/{moiety}/products/').json()['results']
        self.assertTrue(any(p['brand_name'] == 'Mocklin Amlodipine 5 (maleate)' for p in products))
        sources = self.api.get('/api/v1/medicine-sources/').json()['results']
        self.assertEqual(sources[0]['is_demo'], True)

    def test_links_and_saved_comparisons_owner_only(self):
        med = Medication.objects.create(user=self.user, name='Paracetamol', start_date=datetime.date(2026, 1, 1))
        response = self.api.post('/api/v1/my-product-links/', {'product': self.p.pk, 'medication': med.pk}, format='json')
        self.assertEqual(response.status_code, 400)                 # confirm missing
        response = self.api.post('/api/v1/my-product-links/', {'product': self.p.pk, 'medication': med.pk,
                                                                'confirm': True}, format='json')
        self.assertEqual(response.status_code, 201)
        link_id = response.json()['id']
        saved = self.api.post('/api/v1/saved-comparisons/', {'ids': [self.p.pk, self.q.pk]}, format='json').json()
        other = APIClient()
        other.force_authenticate(self.other)
        self.assertEqual(other.get('/api/v1/my-product-links/').json()['results'], [])
        self.assertEqual(other.delete(f'/api/v1/my-product-links/{link_id}/').status_code, 404)
        self.assertEqual(other.get(f'/api/v1/saved-comparisons/{saved["id"]}/').status_code, 404)
        self.assertEqual(other.post('/api/v1/my-product-links/', {'product': self.p.pk, 'medication': med.pk,
                                                                   'confirm': True}, format='json').status_code, 404)
        self.assertEqual(self.api.get(f'/api/v1/saved-comparisons/{saved["id"]}/').status_code, 200)
        self.assertEqual(self.api.delete(f'/api/v1/my-product-links/{link_id}/').status_code, 204)

    def test_auth_and_csrf(self):
        self.assertIn(APIClient().get('/api/v1/medicine-products/').status_code, (401, 403))
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post('/api/v1/saved-comparisons/', {'ids': [self.p.pk, self.q.pk]},
                                     format='json').status_code, 403)
