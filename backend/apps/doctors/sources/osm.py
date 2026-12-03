"""Clinic locations from an OpenStreetMap (Overpass) JSON export — OFFLINE.

No network request is made here: an administrator saves an Overpass result
(amenity=hospital|clinic|doctors|dentist, healthcare=laboratory) to a file
and imports it. OSM provides names, addresses, coordinates, phone, website and
opening hours as mapped by volunteers. It does NOT establish professional
verification, availability or prices. Data is ODbL — "© OpenStreetMap
contributors". Partial by nature: missing objects are never deactivated.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.pharmacies.models import DataSource
from apps.pharmacies.sources.osm import _address, _website

from ..models import Clinic

KINDS = {('amenity', 'hospital'): Clinic.Kind.HOSPITAL, ('amenity', 'clinic'): Clinic.Kind.OTHER,
         ('amenity', 'doctors'): Clinic.Kind.OTHER, ('amenity', 'dentist'): Clinic.Kind.DENTAL,
         ('healthcare', 'laboratory'): Clinic.Kind.LABORATORY}


def _kind(tags):
    for (key, value), kind in KINDS.items():
        if tags.get(key) == value:
            return kind
    return None


def parse(payload):
    for element in (payload or {}).get('elements', []):
        tags = element.get('tags') or {}
        kind = _kind(tags)
        name = (tags.get('name') or tags.get('name:en') or '').strip()
        if kind is None or not name:
            continue
        lat = element.get('lat', (element.get('center') or {}).get('lat'))
        lon = element.get('lon', (element.get('center') or {}).get('lon'))
        yield {'external_id': f"{element.get('type', 'node')}/{element.get('id')}", 'name': name[:160], 'kind': kind,
               'address': _address(tags)[:255],
               'latitude': Decimal(str(lat)).quantize(Decimal('0.000001')) if lat is not None else None,
               'longitude': Decimal(str(lon)).quantize(Decimal('0.000001')) if lon is not None else None,
               'phone': (tags.get('phone') or tags.get('contact:phone') or '')[:60],
               'website': _website(tags)[:200], 'opening_hours': (tags.get('opening_hours') or '')[:255]}


def import_payload(city, payload):
    """Returns (created, updated, skipped). Invalid records are skipped."""
    source = DataSource.objects.get(code='osm')
    now = timezone.now()
    created = updated = skipped = 0
    for record in parse(payload):
        external_id = record.pop('external_id')
        clinic = Clinic.objects.filter(source=source, external_id=external_id).first()
        is_new = clinic is None
        clinic = clinic or Clinic(source=source, external_id=external_id)
        for key, value in {**record, 'city': city, 'country': city.country, 'data_updated_at': now,
                           'is_active': True}.items():
            setattr(clinic, key, value)
        try:
            clinic.full_clean(validate_unique=False)
        except ValidationError:
            skipped += 1
            continue
        clinic.save()
        created += is_new
        updated += not is_new
    source.last_synced_at = now
    source.save(update_fields=['last_synced_at'])
    return created, updated, skipped
