"""Shared upsert logic for all data sources."""

from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone

from ..models import CatalogMedicine, DataSource, Offer, Pharmacy, PriceRecord


class SourceError(Exception):
    """The source could not be reached or returned unusable data."""


@dataclass
class SyncResult:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    deactivated: int = 0
    messages: list = field(default_factory=list)


def get_source(code):
    return DataSource.objects.get(code=code)


def upsert_pharmacy(source, external_id, *, city, data_updated_at, **fields):
    """Validate first, then save — invalid records raise ValidationError and are not stored."""
    pharmacy = Pharmacy.objects.filter(source=source, external_id=str(external_id)).first()
    created = pharmacy is None
    if created:
        pharmacy = Pharmacy(source=source, external_id=str(external_id))
    for key, value in {**fields, 'country': city.country, 'city': city,
                       'data_updated_at': data_updated_at, 'is_active': True}.items():
        setattr(pharmacy, key, value)
    pharmacy.full_clean(validate_unique=False)
    pharmacy.save()
    return pharmacy, created


def upsert_medicine(source, external_id, **fields):
    return CatalogMedicine.objects.update_or_create(
        source=source, external_id=str(external_id), defaults=fields)


@transaction.atomic
def upsert_offer(pharmacy, medicine, source, *, price, currency, availability, quantity=None,
                 data_updated_at=None):
    """Create/update an offer and add a history row when price or availability changes."""
    data_updated_at = data_updated_at or timezone.now()
    offer = Offer.objects.filter(pharmacy=pharmacy, medicine=medicine).first()
    if offer is not None and offer.data_updated_at >= data_updated_at:
        return offer, False  # older or repeated report: never overwrite newer data
    changed = offer is None or offer.price != price or offer.availability != availability \
        or offer.currency != (currency or '').upper()
    if offer is None:
        offer = Offer(pharmacy=pharmacy, medicine=medicine, source=source)
    offer.source = source
    offer.price = price
    offer.currency = currency
    offer.availability = availability
    offer.quantity = quantity
    offer.data_updated_at = data_updated_at
    offer.save()  # model save drops values the source does not provide
    if changed:
        PriceRecord.objects.create(offer=offer, price=offer.price, currency=offer.currency,
                                   availability=offer.availability, recorded_at=data_updated_at)
    return offer, changed


def deactivate_missing(source, city, seen_ids):
    """Pharmacies the source no longer lists in this city are hidden, not deleted."""
    stale = Pharmacy.objects.filter(source=source, city=city, is_active=True) \
        .exclude(external_id__in=[str(i) for i in seen_ids])
    return stale.update(is_active=False)


def mark_synced(source):
    source.last_synced_at = timezone.now()
    source.save(update_fields=['last_synced_at'])
