"""Stage 6 — Pharmacy Finder. Synthetic data only; no network access
(the OSM importer is tested with in-memory Overpass payloads)."""

import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import City, Country

from . import services
from .currency import currency_for_country, format_price
from .models import (CatalogMedicine, DataSource, FavoritePharmacy, Offer, Pharmacy, PharmacyView,
                     PriceRecord, SearchQuery)
from .sources import demo, osm
from .sources.base import SourceError, upsert_offer, upsert_pharmacy

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'


def make_user(email='anna@example.test', city='Dushanbe'):
    city_obj = City.objects.get(name=city) if city else None
    return User.objects.create_user(email=email, password=PASSWORD, first_name='Anna', last_name='Tester',
                                    city=city_obj, country=city_obj.country if city_obj else None)


def real_source(code='test-partner', **extra):
    defaults = dict(name='Test partner (synthetic)', kind=DataSource.Kind.PARTNER, provides_prices=True,
                    provides_availability=True, provides_quantity=False)
    defaults.update(extra)
    return DataSource.objects.create(code=code, **defaults)


def pharmacy(source, city='Dushanbe', name='Synthetic Pharmacy', lat='38.56', lng='68.78', ext=None, **extra):
    city_obj = City.objects.get(name=city)
    return upsert_pharmacy(source, ext or f'{city}-{name}', city=city_obj, data_updated_at=timezone.now(),
                           name=name, address='Synthetic street 1',
                           latitude=Decimal(lat) if lat else None, longitude=Decimal(lng) if lng else None,
                           **extra)[0]


def medicine(source, name='Testomycin', ingredient='Testamine', strength='10 mg', form='tablet', ext=None):
    return CatalogMedicine.objects.create(source=source, external_id=ext or f'{name}-{strength}-{form}',
                                          name=name, active_ingredient=ingredient, strength=strength,
                                          form=form, manufacturer='Synthetic Labs')


class Fixture(TestCase):
    """DEMO data for Dushanbe and Tashkent, plus one synthetic 'real' partner pharmacy."""

    def setUp(self):
        self.demo = DataSource.objects.get(code='demo')
        self.dushanbe = City.objects.get(name='Dushanbe')
        self.tashkent = City.objects.get(name='Tashkent')
        demo.load_city(self.dushanbe)
        demo.load_city(self.tashkent)
        self.user = make_user()
        self.client.force_login(self.user)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.tashkent_pharmacy = Pharmacy.objects.filter(city=self.tashkent).first()


# ======================================================================
# City rule
# ======================================================================

class CityFilterTests(Fixture):
    def test_only_profile_city_pharmacies_are_listed(self):
        ids = {p.pk for p in services.pharmacies_in_city(self.user)}
        self.assertTrue(ids)
        self.assertEqual(set(Pharmacy.objects.filter(pk__in=ids).values_list('city__name', flat=True)), {'Dushanbe'})
        api_ids = {p['id'] for p in self.api.get('/api/v1/pharmacies/').json()['results']}
        self.assertEqual(api_ids, ids)
        page = self.client.get(reverse('pharmacies:index')).content.decode()
        self.assertIn('Dushanbe', page)
        self.assertNotIn('Tashkent', page)

    def test_other_city_cannot_be_reached_by_url_or_parameters(self):
        pk = self.tashkent_pharmacy.pk
        self.assertEqual(self.client.get(reverse('pharmacies:detail', args=[pk])).status_code, 404)
        self.assertEqual(self.api.get(f'/api/v1/pharmacies/{pk}/').status_code, 404)
        self.assertEqual(self.api.get(f'/api/v1/pharmacies/{pk}/inventory/').status_code, 404)
        self.assertEqual(self.client.post(reverse('pharmacies:favorite', args=[pk]), {'on': '1'}).status_code, 404)
        self.assertEqual(self.api.post('/api/v1/favorites/', {'pharmacy_id': pk}, format='json').status_code, 404)
        # Extra parameters are ignored — there is no way to choose another city.
        for params in ({'city': self.tashkent.pk}, {'city': 'Tashkent'}, {'country': 'UZ'}):
            ids = {p['id'] for p in self.api.get('/api/v1/pharmacies/', params).json()['results']}
            self.assertNotIn(pk, ids)
            found = self.api.get('/api/v1/pharmacies/search/', {'q': 'para', **params}).json()['results']
            self.assertTrue(all(o['pharmacy']['id'] != pk for o in found))
            self.assertTrue(all(o['currency'] == 'TJS' for o in found))

    def test_country_must_match_city(self):
        mismatched = Pharmacy(source=self.demo, external_id='bad', name='X', city=self.dushanbe,
                              country=Country.objects.get(code='UZ'), data_updated_at=timezone.now())
        with self.assertRaises(ValidationError):
            mismatched.full_clean()

    def test_user_without_city_gets_no_pharmacies(self):
        nocity = make_user('nocity@example.test', city=None)
        api = APIClient()
        api.force_authenticate(nocity)
        self.assertEqual(api.get('/api/v1/pharmacies/').status_code, 400)
        self.assertIn('city', api.get('/api/v1/pharmacies/search/', {'q': 'para'}).json())
        self.assertEqual(api.get('/api/v1/medicine-prices/', {'medicine': CatalogMedicine.objects.first().pk}).status_code, 400)
        self.client.force_login(nocity)
        for url in (reverse('pharmacies:index'), reverse('pharmacies:search') + '?q=para',
                    reverse('pharmacies:detail', args=[self.tashkent_pharmacy.pk])):
            page = self.client.get(url)
            self.assertContains(page, 'Choose your city first')
            self.assertNotContains(page, 'DEMO Pharmacy')
        with self.assertRaises(services.CityRequired):
            services.pharmacies_in_city(nocity)

    def test_changing_profile_city_changes_results(self):
        self.user.city = self.tashkent
        self.user.country = self.tashkent.country
        self.user.save()
        cities = set(services.pharmacies_in_city(self.user).values_list('city__name', flat=True))
        self.assertEqual(cities, {'Tashkent'})


# ======================================================================
# DEMO vs REAL, invented data
# ======================================================================

class DemoRealSeparationTests(Fixture):
    def test_demo_offer_cannot_sit_on_real_pharmacy_and_vice_versa(self):
        partner = real_source()
        real_ph = pharmacy(partner)
        demo_ph = Pharmacy.objects.filter(source=self.demo).first()
        med = CatalogMedicine.objects.filter(source=self.demo).first()
        with self.assertRaises(ValidationError):
            upsert_offer(real_ph, med, self.demo, price=Decimal('5'), currency='TJS', availability='in_stock')
        with self.assertRaises(ValidationError):
            upsert_offer(demo_ph, med, partner, price=Decimal('5'), currency='TJS', availability='in_stock')

    def test_demo_is_labelled_everywhere(self):
        page = self.client.get(reverse('pharmacies:index')).content.decode()
        self.assertIn('DEMO data.', page)
        self.assertIn('src--demo', page)
        search = self.client.get(reverse('pharmacies:search'), {'q': 'Ibuprofen'}).content.decode()
        self.assertIn('DEMO data.', search)
        self.assertGreater(search.count('>DEMO<'), 1)
        demo_ph = Pharmacy.objects.filter(source=self.demo, city=self.dushanbe).first()
        detail = self.client.get(reverse('pharmacies:detail', args=[demo_ph.pk])).content.decode()
        self.assertIn('DEMO data.', detail)
        api = self.api.get('/api/v1/pharmacies/search/', {'q': 'Ibuprofen'}).json()
        self.assertTrue(api['results'])
        self.assertTrue(all(o['is_demo'] and o['source'] == 'demo' for o in api['results']))
        self.assertTrue(self.api.get(f'/api/v1/pharmacies/{demo_ph.pk}/').json()['is_demo'])
        self.assertTrue(self.api.get(f'/api/v1/pharmacies/{demo_ph.pk}/').json()['source']['is_demo'])

    def test_demo_has_no_invented_contacts_or_quantities(self):
        demo_pharmacies = Pharmacy.objects.filter(source=self.demo)
        self.assertFalse(demo_pharmacies.exclude(phone='').exists())
        self.assertFalse(demo_pharmacies.exclude(website='').exists())
        self.assertFalse(Offer.objects.filter(source=self.demo).exclude(quantity=None).exists())
        self.assertTrue(all('DEMO' in p.name for p in demo_pharmacies))

    def test_values_a_source_does_not_provide_are_never_stored(self):
        osm_source = DataSource.objects.get(code='osm')  # locations only
        osm_ph = pharmacy(osm_source, name='OSM Pharmacy (synthetic)')
        med = medicine(osm_source)
        offer, _ = upsert_offer(osm_ph, med, osm_source, price=Decimal('9.99'), currency='TJS',
                                availability='in_stock', quantity=40)
        self.assertIsNone(offer.price)
        self.assertIsNone(offer.quantity)
        self.assertEqual(offer.availability, 'unknown')
        partner = real_source(code='qty-partner', provides_quantity=True)
        real_ph = pharmacy(partner, name='Partner (synthetic)')
        offer, _ = upsert_offer(real_ph, medicine(partner, ext='p1'), partner, price=Decimal('3'),
                                currency='tjs', availability='limited', quantity=4)
        self.assertEqual((offer.quantity, offer.currency), (4, 'TJS'))

    def test_location_only_pharmacy_says_no_prices(self):
        osm_ph = pharmacy(DataSource.objects.get(code='osm'), name='OSM Pharmacy (synthetic)')
        page = self.client.get(reverse('pharmacies:detail', args=[osm_ph.pk]))
        self.assertContains(page, 'provides locations only')
        self.assertNotContains(page, 'DEMO data.')
        self.assertEqual(self.api.get(f'/api/v1/pharmacies/{osm_ph.pk}/inventory/').json()['results'], [])


# ======================================================================
# Prices, currencies, sorting, staleness, history
# ======================================================================

class PriceTests(Fixture):
    def test_offers_without_price_sort_last(self):
        partner = real_source()
        ph = pharmacy(partner, name='Partner (synthetic)')
        med = medicine(partner, name='Paracetamol', ingredient='Paracetamol', ext='pp')
        Offer.objects.create(pharmacy=ph, medicine=med, source=partner, price=None, currency='',
                             availability='unknown', data_updated_at=timezone.now())
        for sort in ('price', '-price'):
            results = services.search_offers(self.user, q='Paracetamol', sort=sort, record=False)
            self.assertIsNone(results[-1].price, sort)
            prices = [o.price for o in results if o.price is not None]
            self.assertEqual(prices, sorted(prices, reverse=(sort == '-price')))

    def test_currencies_are_never_compared(self):
        partner = real_source()
        ph = pharmacy(partner, name='Partner (synthetic)')
        med = medicine(partner, name='Paracetamol', ingredient='Paracetamol', ext='usd')
        upsert_offer(ph, med, partner, price=Decimal('0.50'), currency='USD', availability='in_stock')
        results = services.search_offers(self.user, q='Paracetamol', record=False)
        currencies = [o.currency for o in results]
        # Local currency block first, the USD offer after it — not mixed in by number.
        self.assertEqual(currencies, sorted(currencies, key=lambda c: c != 'TJS'))
        self.assertEqual(currencies[-1], 'USD')
        # A max price in TJS cannot be checked against a USD price → USD offer left out.
        limited = services.search_offers(self.user, q='Paracetamol', max_price=Decimal('100'), record=False)
        self.assertTrue(limited)
        self.assertTrue(all(o.currency == 'TJS' for o in limited))
        page = self.client.get(reverse('pharmacies:search'), {'q': 'Paracetamol'})
        self.assertContains(page, 'Prices in USD')
        self.assertContains(page, 'does not convert currencies')
        api = self.api.get('/api/v1/pharmacies/search/', {'q': 'Paracetamol'}).json()
        self.assertEqual(api['currencies'], ['TJS', 'USD'])
        self.assertIn('not converted', api['currency_note'])
        groups = services.comparison(self.user, ingredient='Paracetamol')['groups']
        usd_rows = [p for g in groups for row in g['items'] for p in row['prices'] if p['currency'] == 'USD']
        self.assertEqual(len(usd_rows), 1)  # its own row, not merged into the TJS minimum

    def test_currency_helpers(self):
        self.assertEqual(currency_for_country(Country.objects.get(code='TJ')), 'TJS')
        self.assertEqual(currency_for_country('UZ'), 'UZS')
        self.assertEqual(currency_for_country('XX'), '')
        self.assertEqual(format_price(Decimal('21.494'), 'TJS'), '21.49 TJS')
        self.assertEqual(format_price(Decimal('12700.4'), 'UZS'), '12 700 UZS')
        self.assertEqual(format_price(Decimal('4.2'), 'USD'), '$4.20')
        self.assertEqual(format_price(Decimal('3'), 'EUR'), '3.00 €')
        tashkent_offer = Offer.objects.filter(pharmacy__city=self.tashkent).first()
        self.assertEqual(tashkent_offer.currency, 'UZS')

    def test_price_filters_and_validation(self):
        results = services.search_offers(self.user, q='Ibuprofen', max_price=Decimal('40'), in_stock=True, record=False)
        self.assertTrue(all(o.price <= 40 and o.availability in ('in_stock', 'limited') for o in results))
        self.assertEqual(self.api.get('/api/v1/pharmacies/search/', {'q': 'x', 'max_price': 'abc'}).status_code, 400)
        self.assertEqual(self.api.get('/api/v1/pharmacies/search/', {'q': 'x', 'max_price': '-1'}).status_code, 400)
        self.assertEqual(self.api.get('/api/v1/pharmacies/search/', {'q': 'x', 'sort': 'evil'}).status_code, 400)
        self.assertEqual(self.api.get('/api/v1/pharmacies/search/').status_code, 400)
        page = self.client.get(reverse('pharmacies:search'), {'q': 'Ibuprofen', 'max_price': 'abc'})
        self.assertContains(page, 'Enter a valid price')
        self.assertEqual(page.context['results'], [])
        with self.assertRaises(ValidationError):
            ph = Pharmacy.objects.filter(source=self.demo).first()
            Offer(pharmacy=ph, medicine=CatalogMedicine.objects.first(), source=self.demo, price=Decimal('-1'),
                  currency='TJS', data_updated_at=timezone.now()).save()

    def test_stale_offers_are_marked(self):
        offer = Offer.objects.filter(pharmacy__city=self.dushanbe).first()
        Offer.objects.filter(pk=offer.pk).update(data_updated_at=timezone.now() - datetime.timedelta(days=8))
        offer.refresh_from_db()
        self.assertTrue(offer.is_stale)
        page = self.client.get(reverse('pharmacies:detail', args=[offer.pharmacy_id]))
        self.assertContains(page, 'outdated')
        data = self.api.get(f'/api/v1/pharmacies/{offer.pharmacy_id}/inventory/').json()['results']
        self.assertTrue(next(o for o in data if o['id'] == offer.pk)['is_stale'])

    def test_history_records_only_changes_and_ignores_older_reports(self):
        partner = real_source()
        ph = pharmacy(partner, name='Partner (synthetic)')
        med = medicine(partner, ext='h')
        now = timezone.now()
        upsert_offer(ph, med, partner, price=Decimal('10'), currency='TJS', availability='in_stock', data_updated_at=now)
        upsert_offer(ph, med, partner, price=Decimal('10'), currency='TJS', availability='in_stock',
                     data_updated_at=now + datetime.timedelta(hours=1))   # same values → no history row
        upsert_offer(ph, med, partner, price=Decimal('12'), currency='TJS', availability='limited',
                     data_updated_at=now + datetime.timedelta(hours=2))
        offer, changed = upsert_offer(ph, med, partner, price=Decimal('1'), currency='TJS',
                                      availability='in_stock', data_updated_at=now - datetime.timedelta(days=1))
        self.assertFalse(changed)                      # an older report never overwrites newer data
        self.assertEqual(offer.price, Decimal('12'))
        self.assertEqual(list(PriceRecord.objects.filter(offer=offer).order_by('recorded_at')
                              .values_list('price', flat=True)), [Decimal('10'), Decimal('12')])


# ======================================================================
# Coordinates and map
# ======================================================================

class CoordinateTests(Fixture):
    def test_pharmacy_without_coordinates(self):
        no_coords = Pharmacy.objects.filter(source=self.demo, city=self.dushanbe, latitude=None)
        self.assertEqual(no_coords.count(), 1)  # the DEMO set has one on purpose
        ph = no_coords.get()
        self.assertFalse(ph.has_location)
        points = services.map_points(services.pharmacies_in_city(self.user))
        self.assertNotIn(ph.pk, [p['id'] for p in points])
        self.assertEqual(len(points), 3)
        index = self.client.get(reverse('pharmacies:index'))
        self.assertContains(index, 'not on the map (no coordinates)')
        self.assertContains(index, '3 of 4 pharmacies have known coordinates')
        detail = self.client.get(reverse('pharmacies:detail', args=[ph.pk]))
        self.assertContains(detail, 'did not provide coordinates')
        self.assertIsNone(self.api.get(f'/api/v1/pharmacies/{ph.pk}/').json()['latitude'])

    def test_invalid_coordinates_rejected(self):
        for lat, lng in (('95', '10'), ('10', '200')):
            with self.assertRaises(ValidationError):
                pharmacy(self.demo, name=f'Bad {lat}', lat=lat, lng=lng)
        with self.assertRaises(ValidationError):
            pharmacy(self.demo, name='Half', lat='38.5', lng=None)

    def test_map_page_has_attribution_and_verified_assets(self):
        page = self.client.get(reverse('pharmacies:index')).content.decode()
        self.assertIn('OpenStreetMap', page)
        self.assertIn('leaflet@1.9.4/dist/leaflet.js', page)
        self.assertIn('sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=', page)
        self.assertIn('sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=', page)
        self.assertIn('data-map-fallback', page)


# ======================================================================
# Per-user isolation, comparison safety
# ======================================================================

class IsolationTests(Fixture):
    def test_favorites_views_and_searches_are_private(self):
        ph = services.pharmacies_in_city(self.user).first()
        self.client.post(reverse('pharmacies:favorite', args=[ph.pk]), {'on': '1'})
        self.client.get(reverse('pharmacies:detail', args=[ph.pk]))
        self.client.get(reverse('pharmacies:search'), {'q': 'Ibuprofen'})
        self.assertEqual(SearchQuery.objects.get(user=self.user).text, 'Ibuprofen')

        other = make_user('other@example.test')
        api = APIClient()
        api.force_authenticate(other)
        self.assertEqual(api.get('/api/v1/favorites/').json()['count'], 0)
        fav = FavoritePharmacy.objects.get(user=self.user)
        self.assertEqual(api.delete(f'/api/v1/favorites/{fav.pk}/').status_code, 404)
        self.assertTrue(FavoritePharmacy.objects.filter(pk=fav.pk).exists())
        self.client.force_login(other)
        page = self.client.get(reverse('pharmacies:index'))
        self.assertEqual(page.context['favorites'], [])
        self.assertEqual(page.context['recent_views'], [])
        self.assertEqual(page.context['recent_searches'], [])
        self.assertEqual(PharmacyView.objects.filter(user=other).count(), 0)

    def test_favorites_api_and_csrf(self):
        ph = services.pharmacies_in_city(self.user).first()
        r = self.api.post('/api/v1/favorites/', {'pharmacy_id': ph.pk}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.api.post('/api/v1/favorites/', {'pharmacy_id': ph.pk}, format='json').status_code, 200)
        self.assertEqual(self.api.post('/api/v1/favorites/', {'pharmacy_id': 'x'}, format='json').status_code, 400)
        self.assertEqual(self.api.get('/api/v1/favorites/').json()['count'], 1)
        self.assertEqual(self.api.delete(f"/api/v1/favorites/{r.json()['id']}/").status_code, 204)
        client = APIClient(enforce_csrf_checks=True)
        client.login(email='anna@example.test', password=PASSWORD)
        self.assertEqual(client.post('/api/v1/favorites/', {'pharmacy_id': ph.pk}, format='json').status_code, 403)
        from django.test import Client
        web = Client(enforce_csrf_checks=True)
        web.force_login(self.user)
        self.assertEqual(web.post(reverse('pharmacies:favorite', args=[ph.pk]), {'on': '1'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('pharmacies:favorite', args=[ph.pk])).status_code, 405)

    def test_unsafe_redirect_after_favorite_is_ignored(self):
        ph = services.pharmacies_in_city(self.user).first()
        r = self.client.post(reverse('pharmacies:favorite', args=[ph.pk]), {'on': '1', 'next': 'https://evil.example/'})
        self.assertEqual(r['Location'], f'/app/pharmacies/{ph.pk}/')

    def test_all_endpoints_require_login(self):
        anon = APIClient()
        for url in ('/api/v1/pharmacies/', '/api/v1/pharmacies/search/?q=a', '/api/v1/medicines/catalog/',
                    '/api/v1/medicine-prices/?medicine=1', '/api/v1/medicine-comparison/?ingredient=a',
                    '/api/v1/favorites/'):
            self.assertIn(anon.get(url).status_code, (401, 403), url)
        self.client.logout()
        url = reverse('pharmacies:index')
        self.assertRedirects(self.client.get(url), f"{reverse('accounts:login')}?next={url}")

    def test_catalog_is_read_only(self):
        self.assertEqual(self.api.post('/api/v1/medicines/catalog/', {'name': 'X'}, format='json').status_code, 405)
        med = CatalogMedicine.objects.first()
        self.assertEqual(self.api.patch(f'/api/v1/medicines/catalog/{med.pk}/', {'name': 'X'}, format='json').status_code, 405)
        self.assertEqual(self.api.delete(f'/api/v1/medicines/catalog/{med.pk}/').status_code, 405)
        self.assertEqual(self.api.delete(f'/api/v1/pharmacies/{Pharmacy.objects.first().pk}/').status_code, 405)


class ComparisonTests(Fixture):
    def test_same_name_different_strength_or_form_are_separate(self):
        groups = services.comparison(self.user, ingredient='Ibuprofen')['groups']
        keys = {(g['strength'], g['form']) for g in groups}
        self.assertEqual(keys, {('200 mg', 'tablet'), ('400 mg', 'tablet'), ('200 mg', 'capsule')})

    def test_comparison_never_claims_interchangeability_and_changes_nothing(self):
        from apps.medicines.models import Medication
        user_med = Medication.objects.create(user=self.user, name='Ibuprofen', strength='200 mg',
                                             start_date=datetime.date(2026, 11, 1))
        page = self.client.get(reverse('pharmacies:compare'), {'ingredient': 'Ibuprofen'}).content.decode().lower()
        self.assertIn('not automatically interchangeable', page)
        self.assertIn('doctor or pharmacist', page)
        for claim in ('equivalent', 'same as', 'can replace', 'substitute for', 'generic of'):
            self.assertNotIn(claim, page)
        api = self.api.get('/api/v1/medicine-comparison/', {'ingredient': 'Ibuprofen'}).json()
        self.assertIsNone(api['interchangeable'])
        self.assertIn('Ask your doctor or pharmacist', api['note'])
        self.assertEqual(self.api.get('/api/v1/medicine-comparison/').status_code, 400)
        self.assertEqual(self.api.get('/api/v1/medicine-comparison/', {'medicine': 'x'}).status_code, 400)
        user_med.refresh_from_db()
        self.assertEqual((user_med.name, user_med.strength), ('Ibuprofen', '200 mg'))
        self.assertEqual(Medication.objects.count(), 1)

    def test_empty_states(self):
        self.assertContains(self.client.get(reverse('pharmacies:search'), {'q': 'zzzz-none'}), 'Nothing found in Dushanbe')
        self.assertContains(self.client.get(reverse('pharmacies:search')), 'What are you looking for?')
        self.assertContains(self.client.get(reverse('pharmacies:compare')), 'Choose an active ingredient')
        self.assertContains(self.client.get(reverse('pharmacies:compare'), {'ingredient': 'Nothingium'}), 'Nothing to compare')
        empty_city_user = make_user('kulob@example.test', city='Kulob')
        self.client.force_login(empty_city_user)
        page = self.client.get(reverse('pharmacies:index'))
        self.assertContains(page, 'No pharmacy data for Kulob yet')
        self.assertContains(page, 'does not invent pharmacies')


# ======================================================================
# Loaders and importers (no network)
# ======================================================================

OSM_PAYLOAD = {'elements': [
    {'type': 'node', 'id': 101, 'lat': 38.57, 'lon': 68.79,
     'tags': {'amenity': 'pharmacy', 'name': 'Synthetic OSM Pharmacy', 'addr:street': 'Test street',
              'addr:housenumber': '5', 'phone': '+000 0000', 'website': 'https://example.test',
              'opening_hours': 'Mo-Su 08:00-20:00'}},
    {'type': 'way', 'id': 202, 'center': {'lat': 38.55, 'lon': 68.77},
     'tags': {'amenity': 'pharmacy', 'name': 'Way Pharmacy (synthetic)'}},
    {'type': 'node', 'id': 303, 'lat': 38.5, 'lon': 68.7, 'tags': {'amenity': 'pharmacy'}},      # no name
    {'type': 'node', 'id': 404, 'lat': 38.5, 'lon': 68.7, 'tags': {'amenity': 'hospital', 'name': 'H'}},
    {'type': 'node', 'id': 505, 'lat': 123.0, 'lon': 68.7, 'tags': {'amenity': 'pharmacy', 'name': 'Bad coords'}},
    {'type': 'node', 'id': 606, 'lat': 38.58, 'lon': 68.81,
     'tags': {'amenity': 'pharmacy', 'name': 'Bad link (synthetic)', 'website': 'javascript:alert(1)'}},
    {'type': 'node', 'id': 707, 'tags': {'amenity': 'pharmacy', 'name': 'No coordinates (synthetic)'}},
]}


class LoaderTests(TestCase):
    def setUp(self):
        self.dushanbe = City.objects.get(name='Dushanbe')

    def test_demo_loader_is_idempotent(self):
        demo.load_city(self.dushanbe)
        counts = (Pharmacy.objects.count(), CatalogMedicine.objects.count(), Offer.objects.count(),
                  PriceRecord.objects.count())
        demo.load_city(self.dushanbe)
        call_command('load_demo_pharmacies', '--city', 'Dushanbe', stdout=StringIO())
        self.assertEqual((Pharmacy.objects.count(), CatalogMedicine.objects.count(), Offer.objects.count(),
                          PriceRecord.objects.count()), counts)
        with self.assertRaises(CommandError):
            call_command('load_demo_pharmacies', '--city', 'Atlantis', stdout=StringIO())

    def test_osm_import_skips_bad_records_and_is_idempotent(self):
        result = osm.import_city(self.dushanbe, payload=OSM_PAYLOAD)
        self.assertEqual((result.created, result.skipped), (4, 1))  # bad coordinates skipped
        imported = {p.external_id: p for p in Pharmacy.objects.filter(source__code='osm')}
        self.assertEqual(set(imported), {'node/101', 'way/202', 'node/606', 'node/707'})
        good = imported['node/101']
        self.assertEqual((good.address, good.phone, good.website, good.opening_hours),
                         ('Test street 5', '+000 0000', 'https://example.test', 'Mo-Su 08:00-20:00'))
        self.assertEqual(imported['node/606'].website, '')            # unsafe link dropped, pharmacy kept
        self.assertFalse(imported['node/707'].has_location)
        self.assertFalse(Offer.objects.filter(pharmacy__source__code='osm').exists())  # OSM gives no prices
        again = osm.import_city(self.dushanbe, payload=OSM_PAYLOAD)
        self.assertEqual((again.created, again.updated), (0, 4))
        self.assertEqual(Pharmacy.objects.filter(source__code='osm').count(), 4)
        smaller = {'elements': OSM_PAYLOAD['elements'][:1]}
        third = osm.import_city(self.dushanbe, payload=smaller)
        self.assertEqual(third.deactivated, 3)  # no longer listed → hidden, not deleted
        self.assertEqual(Pharmacy.objects.filter(source__code='osm', is_active=True).count(), 1)

    def test_osm_network_errors_are_reported_cleanly(self):
        import urllib.error
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('down')):
            with self.assertRaises(SourceError):
                osm.import_city(self.dushanbe)
            with self.assertRaises(CommandError):
                call_command('import_osm_pharmacies', '--city', 'Dushanbe', stdout=StringIO())
        self.assertFalse(Pharmacy.objects.filter(source__code='osm').exists())

    def test_osm_request_identifies_the_app(self):
        captured = {}

        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"elements": []}'

        def fake_urlopen(request, timeout):
            captured['ua'] = request.get_header('User-agent')
            captured['body'] = request.data.decode()
            return FakeResponse()
        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            osm.import_city(self.dushanbe)
        self.assertIn('MY-HEALTH', captured['ua'])
        self.assertIn('amenity', captured['body'])
