"""Real pharmacy locations from OpenStreetMap via the Overpass API.

Provides names, addresses, coordinates, phone, website and opening hours as
mapped by OSM contributors. It provides NO prices, availability or stock.

Usage rules (Overpass / OSMF): identify the app with a User-Agent, keep to a
few small queries, no parallel requests, back off on 429/406/5xx. Data is
ODbL — show "© OpenStreetMap contributors". Run it by hand:

    python manage.py import_osm_pharmacies --city Dushanbe
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import CityLocation
from .base import SourceError, SyncResult, deactivate_missing, get_source, mark_synced, upsert_pharmacy
from django.utils.translation import gettext

logger = logging.getLogger(__name__)

RADIUS_DEG = Decimal('0.12')    # ≈ 13 km around the city centre
TIMEOUT_SECONDS = 60
MAX_RESULTS = 500


def build_query(centre):
    south, north = centre.latitude - RADIUS_DEG, centre.latitude + RADIUS_DEG
    west, east = centre.longitude - RADIUS_DEG, centre.longitude + RADIUS_DEG
    return (f'[out:json][timeout:{TIMEOUT_SECONDS - 10}];'
            f'nwr["amenity"="pharmacy"]({south},{west},{north},{east});'
            f'out center tags {MAX_RESULTS};')


def fetch(query, endpoint=None):
    endpoint = endpoint or settings.OVERPASS_ENDPOINT
    request = urllib.request.Request(
        endpoint, data=urllib.parse.urlencode({'data': query}).encode(),
        headers={'User-Agent': settings.EXTERNAL_USER_AGENT, 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise SourceError(gettext('Overpass returned HTTP {code}. The public server may be busy; try again later (wait at least 30 s).').format(code=exc.code)) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SourceError(gettext('Overpass could not be reached (network error or timeout).')) from exc
    except json.JSONDecodeError as exc:
        raise SourceError(gettext('Overpass returned data that is not JSON.')) from exc


def _address(tags):
    street = ' '.join(filter(None, [tags.get('addr:street'), tags.get('addr:housenumber')]))
    parts = [street, tags.get('addr:city')]
    return ', '.join(p for p in parts if p) or tags.get('addr:full', '')


def _website(tags):
    url = (tags.get('website') or tags.get('contact:website') or '').strip()
    return url if url.startswith(('https://', 'http://')) else ''


def parse_elements(payload):
    """Yield dicts for elements that look like real, named pharmacies."""
    for element in payload.get('elements', []):
        tags = element.get('tags') or {}
        if tags.get('amenity') != 'pharmacy':
            continue
        lat = element.get('lat', (element.get('center') or {}).get('lat'))
        lon = element.get('lon', (element.get('center') or {}).get('lon'))
        name = (tags.get('name') or tags.get('name:en') or tags.get('brand') or '').strip()
        if not name:
            continue  # unnamed objects are not useful to a patient
        yield {
            'external_id': f"{element.get('type', 'node')}/{element.get('id')}",
            'name': name[:160],
            'address': _address(tags)[:255],
            'latitude': Decimal(str(lat)).quantize(Decimal('0.000001')) if lat is not None else None,
            'longitude': Decimal(str(lon)).quantize(Decimal('0.000001')) if lon is not None else None,
            'phone': (tags.get('phone') or tags.get('contact:phone') or '')[:60],
            'website': _website(tags)[:200],
            'opening_hours': (tags.get('opening_hours') or '')[:255],
        }


def import_city(city, endpoint=None, payload=None):
    centre = CityLocation.objects.filter(city=city).first()
    if centre is None:
        raise SourceError(gettext('No map centre is known for {city}.').format(city=city))
    if payload is None:
        payload = fetch(build_query(centre), endpoint)
    source = get_source('osm')
    result = SyncResult()
    now = timezone.now()
    seen = []
    for record in parse_elements(payload):
        external_id = record.pop('external_id')
        try:
            _, created = upsert_pharmacy(source, external_id, city=city, data_updated_at=now, **record)
        except ValidationError:
            if record.get('website'):  # a malformed link should not drop the pharmacy
                try:
                    _, created = upsert_pharmacy(source, external_id, city=city, data_updated_at=now,
                                                 **{**record, 'website': ''})
                except ValidationError:
                    result.skipped += 1
                    continue
            else:
                result.skipped += 1
                continue
        seen.append(external_id)
        result.created += created
        result.updated += not created
    result.deactivated = deactivate_missing(source, city, seen)
    mark_synced(source)
    return result
