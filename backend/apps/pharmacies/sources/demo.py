"""Fictional DEMO data so the Pharmacy Finder can be tried out.

Everything here is invented and labelled DEMO: pharmacy names, addresses,
prices and availability. Real active-ingredient names are used so search and
comparison can be tried; manufacturers are fictional. No phone numbers or
websites are generated (they could belong to someone real), and no stock
quantities (the DEMO source does not "report" them).
"""

import datetime
import hashlib
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from ..currency import currency_for_country
from ..models import CityLocation, Offer
from .base import SyncResult, deactivate_missing, get_source, mark_synced, upsert_medicine, \
    upsert_offer, upsert_pharmacy

# (code, name, active ingredient, strength, value, unit, form, pack, category, base price in USD)
CATALOG = [
    ('para-500-tab', 'Paracetamol', 'Paracetamol', '500 mg', '500', 'mg', 'tablet', '20 tablets', 'Pain & fever', '2.0'),
    ('para-120-syr', 'Paracetamol', 'Paracetamol', '120 mg/5 ml', '24', 'mg/ml', 'syrup', '100 ml', 'Pain & fever', '3.5'),
    ('ibu-200-tab', 'Ibuprofen', 'Ibuprofen', '200 mg', '200', 'mg', 'tablet', '20 tablets', 'Pain & fever', '2.5'),
    ('ibu-400-tab', 'Ibuprofen', 'Ibuprofen', '400 mg', '400', 'mg', 'tablet', '20 tablets', 'Pain & fever', '3.8'),
    ('ibu-200-cap-b', 'Ibuprofen Soft', 'Ibuprofen', '200 mg', '200', 'mg', 'capsule', '20 capsules', 'Pain & fever', '4.2'),
    ('amox-500-cap', 'Amoxicillin', 'Amoxicillin', '500 mg', '500', 'mg', 'capsule', '16 capsules', 'Antibiotics (prescription)', '5.0'),
    ('amox-250-susp', 'Amoxicillin', 'Amoxicillin', '250 mg/5 ml', '50', 'mg/ml', 'suspension', '100 ml', 'Antibiotics (prescription)', '6.0'),
    ('metf-850-tab', 'Metformin', 'Metformin', '850 mg', '850', 'mg', 'tablet', '60 tablets', 'Diabetes (prescription)', '4.5'),
    ('ome-20-cap', 'Omeprazole', 'Omeprazole', '20 mg', '20', 'mg', 'capsule', '28 capsules', 'Stomach', '3.9'),
    ('cet-10-tab', 'Cetirizine', 'Cetirizine', '10 mg', '10', 'mg', 'tablet', '10 tablets', 'Allergy', '2.2'),
    ('lor-10-tab', 'Loratadine', 'Loratadine', '10 mg', '10', 'mg', 'tablet', '10 tablets', 'Allergy', '2.1'),
    ('aml-5-tab', 'Amlodipine', 'Amlodipine', '5 mg', '5', 'mg', 'tablet', '30 tablets', 'Heart & blood pressure (prescription)', '3.0'),
    ('aml-10-tab', 'Amlodipine', 'Amlodipine', '10 mg', '10', 'mg', 'tablet', '30 tablets', 'Heart & blood pressure (prescription)', '3.6'),
    ('vitd-1000-cap', 'Vitamin D3', 'Colecalciferol', '1000 IU', '1000', 'IU', 'capsule', '60 capsules', 'Vitamins', '5.5'),
]
MANUFACTURERS = ['Demo Labs (fictional)', 'Sample Pharma (fictional)']
PHARMACY_NAMES = ['DEMO Pharmacy Alpha', 'DEMO Pharmacy Beta', 'DEMO Pharmacy Gamma', 'DEMO Pharmacy Delta']
OFFSETS = [(0.008, 0.010), (-0.012, 0.004), (0.004, -0.015), (-0.006, -0.008)]
# Rough local-currency scale so DEMO numbers look like the right magnitude.
SCALE = {'TJS': '10.9', 'UZS': '12700', 'KZT': '510', 'KGS': '87', 'RUB': '92', 'TRY': '34',
         'AED': '3.67', 'EUR': '0.92', 'GBP': '0.79', 'USD': '1'}
AVAILABILITY = [Offer.Availability.IN_STOCK, Offer.Availability.IN_STOCK, Offer.Availability.LIMITED,
                Offer.Availability.OUT_OF_STOCK]


def _rand(*parts):
    """Deterministic 0..1 value so the DEMO data is the same on every run."""
    digest = hashlib.sha256('|'.join(map(str, parts)).encode()).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def load_city(city, now=None):
    """Create/refresh DEMO pharmacies, catalogue and offers for one city."""
    now = now or timezone.now()
    source = get_source('demo')
    result = SyncResult()
    currency = currency_for_country(city.country)
    scale = Decimal(SCALE.get(currency, '1'))
    centre = CityLocation.objects.filter(city=city).first()

    medicines = []
    for index, (code, name, ingredient, strength, value, unit, form, pack, category, usd) in enumerate(CATALOG):
        medicine, _ = upsert_medicine(
            source, code, name=name, active_ingredient=ingredient, strength=strength,
            strength_value=Decimal(value), strength_unit=unit, form=form, pack_size=pack,
            manufacturer=MANUFACTURERS[index % 2], country_of_origin='Fictional',
            category=category, is_active=True)
        medicines.append((medicine, Decimal(usd)))

    seen = []
    for index, name in enumerate(PHARMACY_NAMES):
        external_id = f'{city.pk}-{index + 1}'
        seen.append(external_id)
        lat = lng = None
        if centre is not None and index < 3:  # the 4th has no coordinates on purpose
            lat = (centre.latitude + Decimal(str(OFFSETS[index][0]))).quantize(Decimal('0.000001'))
            lng = (centre.longitude + Decimal(str(OFFSETS[index][1]))).quantize(Decimal('0.000001'))
        pharmacy, created = upsert_pharmacy(
            source, external_id, city=city, data_updated_at=now,
            name=f'{name} — {city.name}', address=f'DEMO address {index + 1} (fictional), {city.name}',
            latitude=lat, longitude=lng, phone='', website='',
            opening_hours='Mo-Sa 08:00-21:00 (DEMO)' if index != 2 else '24/7 (DEMO)')
        result.created += created
        result.updated += not created

        for m_index, (medicine, usd) in enumerate(medicines):
            roll = _rand(city.pk, index, medicine.external_id)
            if roll < 0.18:
                continue  # not every pharmacy lists every medicine
            factor = Decimal('0.85') + Decimal(str(round(roll, 3))) * Decimal('0.4')
            price = (usd * scale * factor).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            # Some offers are deliberately old so "outdated" can be seen.
            age = datetime.timedelta(days=int(_rand('age', city.pk, index, m_index) * 12))
            history_days = (age + datetime.timedelta(days=20), age + datetime.timedelta(days=10), age)
            for step, days in enumerate(history_days):
                step_price = (price * (Decimal('1.06') - Decimal('0.03') * step)).quantize(Decimal('0.01'))
                upsert_offer(pharmacy, medicine, source, price=step_price, currency=currency,
                             availability=AVAILABILITY[int(_rand('a', city.pk, index, m_index, step) * 4)],
                             data_updated_at=now - days)
    result.deactivated = deactivate_missing(source, city, seen)
    mark_synced(source)
    return result
