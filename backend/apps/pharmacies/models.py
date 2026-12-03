"""Pharmacy Finder: data sources, pharmacies, a medicine catalogue, offers
(price/availability per pharmacy) and user-specific favourites/history.

Every pharmacy, catalogue entry and offer belongs to a DataSource. DEMO
sources are fictional and are never mixed with real data: a DEMO offer can
only be attached to a DEMO pharmacy, and vice versa.
"""

import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.accounts.models import City, Country
from apps.prescriptions.models import PrescriptionItem
from django.utils.translation import gettext, gettext_lazy

STALE_AFTER = datetime.timedelta(days=7)


class DataSource(models.Model):
    class Kind(models.TextChoices):
        DEMO = 'demo', gettext_lazy('DEMO (fictional data)')
        OPEN_DATA = 'open_data', gettext_lazy('Open data')
        PARTNER = 'partner', gettext_lazy('Pharmacy partner API')
        REGISTRY = 'registry', gettext_lazy('Official medicine registry')
        REFERENCE = 'reference', gettext_lazy('Medicine reference database')
        MANUAL = 'manual', gettext_lazy('Registered in MY HEALTH')

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    # What this source really provides. Fields it does not provide stay empty.
    provides_locations = models.BooleanField(default=True)
    provides_prices = models.BooleanField(default=False)
    provides_availability = models.BooleanField(default=False)
    provides_quantity = models.BooleanField(default=False)
    # Medicine product data (Stage 8). A registry is authoritative only for its
    # own jurisdiction, and only for the attributes it really publishes.
    provides_product_data = models.BooleanField(default=False)
    provides_rx_status = models.BooleanField(default=False)
    jurisdiction = models.ForeignKey(Country, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
                                     help_text=gettext_lazy('Country whose registrations this source describes.'))
    license = models.CharField(max_length=120, blank=True)
    attribution = models.CharField(max_length=200, blank=True)
    url = models.URLField(blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def is_demo(self):
        return self.kind == self.Kind.DEMO


class CityLocation(models.Model):
    """Map centre of a profile city (used for the map and for area imports)."""

    city = models.OneToOneField(City, on_delete=models.CASCADE, related_name='location')
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)

    def __str__(self):
        return f'{self.city}: {self.latitude}, {self.longitude}'


class Pharmacy(models.Model):
    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='pharmacies')
    external_id = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    address = models.CharField(max_length=255, blank=True)
    country = models.ForeignKey(Country, on_delete=models.PROTECT, related_name='pharmacies')
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name='pharmacies')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    phone = models.CharField(max_length=60, blank=True)
    website = models.URLField(blank=True)
    opening_hours = models.CharField(max_length=255, blank=True,
                                     help_text=gettext_lazy('As published by the source (e.g. OSM opening_hours).'))
    is_active = models.BooleanField(default=True, db_index=True)
    data_updated_at = models.DateTimeField(help_text=gettext_lazy('When the source last confirmed this record.'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        verbose_name_plural = 'pharmacies'
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'],
                                               name='unique_pharmacy_per_source')]
        indexes = [models.Index(fields=['city', 'is_active'])]

    def __str__(self):
        return self.name

    @property
    def is_demo(self):
        return self.source.is_demo

    @property
    def has_location(self):
        return self.latitude is not None and self.longitude is not None

    def clean(self):
        if self.city_id and self.country_id and self.city.country_id != self.country_id:
            raise ValidationError({'city': gettext('The city does not belong to the country.')})
        if (self.latitude is None) != (self.longitude is None):
            raise ValidationError(gettext('Give both latitude and longitude, or neither.'))
        if self.latitude is not None and not (-90 <= self.latitude <= 90 and -180 <= self.longitude <= 180):
            raise ValidationError(gettext('Coordinates are out of range.'))
        if self.website and not self.website.startswith(('https://', 'http://')):
            raise ValidationError({'website': gettext('Only http(s) links are allowed.')})


class CatalogMedicine(models.Model):
    """A product: the same name with another strength or form is another entry."""

    Form = PrescriptionItem.Form

    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='catalog')
    external_id = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    active_ingredient = models.CharField(max_length=160, db_index=True)
    strength = models.CharField(max_length=60, help_text=gettext_lazy('As on the package, e.g. 500 mg.'))
    strength_value = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    strength_unit = models.CharField(max_length=20, blank=True)
    form = models.CharField(max_length=16, choices=Form.choices)
    pack_size = models.CharField(max_length=60, blank=True, help_text=gettext_lazy('e.g. 20 tablets'))
    manufacturer = models.CharField(max_length=160, blank=True)
    country_of_origin = models.CharField(max_length=80, blank=True)
    category = models.CharField(max_length=80, blank=True)
    is_active = models.BooleanField(default=True)
    # Stage 8: the structured product this pharmacy item is — set only through
    # explicit stable identifiers by a loader, never by fuzzy name matching.
    product = models.ForeignKey('alternatives.MedicineProduct', null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='catalog_items')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'strength_value', 'form', 'id']
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'],
                                               name='unique_catalog_item_per_source')]

    def __str__(self):
        return f'{self.name} {self.strength} {self.get_form_display()}'.strip()

    @property
    def is_demo(self):
        return self.source.is_demo

    @property
    def display_name(self):
        return f'{self.name} {self.strength}'.strip()


class Offer(models.Model):
    """A catalogue medicine at a pharmacy: price, availability, update time."""

    class Availability(models.TextChoices):
        IN_STOCK = 'in_stock', gettext_lazy('In stock')
        LIMITED = 'limited', gettext_lazy('Limited')
        OUT_OF_STOCK = 'out_of_stock', gettext_lazy('Out of stock')
        UNKNOWN = 'unknown', gettext_lazy('Unknown')

    pharmacy = models.ForeignKey(Pharmacy, on_delete=models.CASCADE, related_name='offers')
    medicine = models.ForeignKey(CatalogMedicine, on_delete=models.CASCADE, related_name='offers')
    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='offers')
    price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    availability = models.CharField(max_length=14, choices=Availability.choices,
                                    default=Availability.UNKNOWN)
    quantity = models.PositiveIntegerField(null=True, blank=True,
                                           help_text=gettext_lazy('Only if the source really reports it.'))
    data_updated_at = models.DateTimeField(help_text=gettext_lazy('When the source reported this price.'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['price', 'id']
        constraints = [
            models.UniqueConstraint(fields=['pharmacy', 'medicine'], name='one_offer_per_pharmacy_medicine'),
            models.CheckConstraint(condition=models.Q(price__gte=0) | models.Q(price__isnull=True),
                                   name='offer_price_not_negative'),
        ]

    def __str__(self):
        return f'{self.medicine} @ {self.pharmacy}'

    @property
    def is_demo(self):
        return self.source.is_demo

    @property
    def is_stale(self):
        return timezone.now() - self.data_updated_at > STALE_AFTER

    def clean(self):
        if self.source_id and self.pharmacy_id and self.source.is_demo != self.pharmacy.source.is_demo:
            raise ValidationError(gettext('DEMO and real data cannot be mixed in one offer.'))
        if self.price is not None and not self.currency:
            raise ValidationError({'currency': gettext('A price needs a currency.')})

    def save(self, *args, **kwargs):
        # Never keep values the source does not provide.
        if not self.source.provides_quantity:
            self.quantity = None
        if not self.source.provides_prices:
            self.price = None
        if not self.source.provides_availability:
            self.availability = self.Availability.UNKNOWN
        self.currency = (self.currency or '').upper()
        self.full_clean(exclude=['pharmacy', 'medicine', 'source'])
        super().save(*args, **kwargs)


class PriceRecord(models.Model):
    """Price/availability history of an offer (one row per change)."""

    offer = models.ForeignKey(Offer, on_delete=models.CASCADE, related_name='history')
    price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    availability = models.CharField(max_length=14, choices=Offer.Availability.choices)
    recorded_at = models.DateTimeField()

    class Meta:
        ordering = ['-recorded_at', '-id']


# ---------------------------------------------------------------- per user

class FavoritePharmacy(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='favorite_pharmacies')
    pharmacy = models.ForeignKey(Pharmacy, on_delete=models.CASCADE, related_name='favorited_by')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['user', 'pharmacy'], name='one_favorite_per_pharmacy')]


class PharmacyView(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='pharmacy_views')
    pharmacy = models.ForeignKey(Pharmacy, on_delete=models.CASCADE, related_name='views')
    last_viewed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-last_viewed_at']
        constraints = [models.UniqueConstraint(fields=['user', 'pharmacy'], name='one_view_row_per_pharmacy')]


class SearchQuery(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='pharmacy_searches')
    text = models.CharField(max_length=120)
    city = models.ForeignKey(City, null=True, on_delete=models.SET_NULL, related_name='+')
    filters = models.JSONField(default=dict, blank=True)
    results = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']


ZERO = Decimal('0')
