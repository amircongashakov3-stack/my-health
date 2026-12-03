"""Medicine Alternatives: structured, sourced facts about medicine products.

Safety model
* Every product, ingredient and fact belongs to a pharmacies.DataSource. DEMO
  sources are fictional; their facts can never be "verified".
* A product field without evidence from a verified, non-DEMO source is
  "unverified". Two sources that disagree make the attribute "conflicting".
* Unknown is never treated as a value: release "unknown" is not immediate
  release, prescription status "unknown" is not "no prescription".
* Products are never deleted by imports; they become inactive or withdrawn.
* The user's own records (ProductLink, SavedComparison) are informational:
  nothing here changes prescriptions, medications, schedules or stock.
"""

import hashlib
import json
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.accounts.models import Country
from apps.pharmacies.models import DataSource
from apps.prescriptions.models import PrescriptionItem
from django.utils.translation import gettext, gettext_lazy


def search_key(*parts):
    """Case-folded text for searching (SQLite LIKE is not case-insensitive for Cyrillic)."""
    text = ' '.join(p for p in parts if p)
    return re.sub(r'\s+', ' ', text.casefold().replace('ё', 'е')).strip()[:600]


# ---------------------------------------------------------------- dictionaries

class DoseForm(models.Model):
    """Small internal dictionary of dosage forms (codes can later be mapped to
    external terminologies through ``external_codes``)."""

    class Category(models.TextChoices):
        ORAL_SOLID = 'oral_solid', gettext_lazy('Oral solid')
        ORAL_LIQUID = 'oral_liquid', gettext_lazy('Oral liquid')
        PARENTERAL = 'parenteral', gettext_lazy('Injection / infusion')
        TOPICAL = 'topical', gettext_lazy('Skin')
        INHALATION = 'inhalation', gettext_lazy('Inhalation')
        EYE_EAR_NOSE = 'eye_ear_nose', gettext_lazy('Eye, ear or nose')
        RECTAL_VAGINAL = 'rectal_vaginal', gettext_lazy('Rectal or vaginal')
        TRANSDERMAL = 'transdermal', gettext_lazy('Transdermal')
        OTHER = 'other', gettext_lazy('Other')

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    category = models.CharField(max_length=16, choices=Category.choices)
    legacy_form = models.CharField(max_length=16, choices=PrescriptionItem.Form.choices, blank=True,
                                   help_text=gettext_lazy('The closest form used by prescriptions and medications.'))
    external_codes = models.JSONField(default=dict, blank=True,
                                      help_text=gettext_lazy('Future mapping, e.g. {"edqm": "…"}; empty until verified.'))

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Route(models.Model):
    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    external_codes = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


# ---------------------------------------------------------------- substances

class ActiveIngredient(models.Model):
    """A substance as named in a source. ``moiety`` points to the active
    moiety for a salt (amlodipine besilate → amlodipine); empty means the
    substance is itself the active moiety."""

    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='ingredients')
    external_id = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    search_key = models.CharField(max_length=600, db_index=True, editable=False)
    moiety = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='salts')
    data_updated_at = models.DateTimeField()

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'],
                                               name='unique_ingredient_per_source')]

    def __str__(self):
        return self.name

    @property
    def active_moiety(self):
        return self.moiety or self

    @property
    def is_salt(self):
        return self.moiety_id is not None

    def clean(self):
        if self.moiety_id and self.moiety.moiety_id:
            raise ValidationError({'moiety': gettext('The active moiety must not itself be a salt.')})
        if self.moiety_id and self.moiety.source.is_demo != self.source.is_demo:
            raise ValidationError(gettext('DEMO and real data cannot be mixed.'))

    def save(self, *args, **kwargs):
        names = [self.name] + ([n.name for n in self.names.all()] if self.pk else [])
        self.search_key = search_key(*names)
        super().save(*args, **kwargs)


class IngredientName(models.Model):
    class Kind(models.TextChoices):
        INN = 'inn', gettext_lazy('International nonproprietary name')
        SYNONYM = 'synonym', gettext_lazy('Synonym')
        LOCAL = 'local', gettext_lazy('Local name')

    ingredient = models.ForeignKey(ActiveIngredient, on_delete=models.CASCADE, related_name='names')
    name = models.CharField(max_length=160)
    language = models.CharField(max_length=8, blank=True)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.SYNONYM)

    class Meta:
        ordering = ['kind', 'name']

    def __str__(self):
        return self.name


class IngredientCode(models.Model):
    """External identifiers (future mapping). Informational only."""

    ingredient = models.ForeignKey(ActiveIngredient, on_delete=models.CASCADE, related_name='codes')
    system = models.CharField(max_length=20)
    code = models.CharField(max_length=40)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['ingredient', 'system', 'code'],
                                               name='unique_ingredient_code')]


class Manufacturer(models.Model):
    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='manufacturers')
    external_id = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    search_key = models.CharField(max_length=600, db_index=True, editable=False)
    country = models.ForeignKey(Country, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    country_text = models.CharField(max_length=80, blank=True,
                                    help_text=gettext_lazy('As published, when the country is not in the list.'))

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'],
                                               name='unique_manufacturer_per_source')]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.search_key = search_key(self.name)
        super().save(*args, **kwargs)


# ---------------------------------------------------------------- products

class MedicineProduct(models.Model):
    """A medicine product as registered (or described) by one source."""

    class Release(models.TextChoices):
        IMMEDIATE = 'immediate', gettext_lazy('Immediate release')
        EXTENDED = 'extended', gettext_lazy('Extended / prolonged release')
        DELAYED = 'delayed', gettext_lazy('Delayed release (e.g. gastro-resistant)')
        OTHER_MODIFIED = 'other_modified', gettext_lazy('Other modified release')
        UNKNOWN = 'unknown', gettext_lazy('Not documented')

    class RxStatus(models.TextChoices):
        PRESCRIPTION = 'rx', gettext_lazy('Prescription only')
        OTC = 'otc', gettext_lazy('Without prescription')
        UNKNOWN = 'unknown', gettext_lazy('Not documented')

    class Status(models.TextChoices):
        ACTIVE = 'active', gettext_lazy('Active')
        INACTIVE = 'inactive', gettext_lazy('No longer listed by the source')
        WITHDRAWN = 'withdrawn', gettext_lazy('Withdrawn')

    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='products')
    external_id = models.CharField(max_length=80)
    brand_name = models.CharField(max_length=160)
    search_key = models.CharField(max_length=600, db_index=True, editable=False)
    dose_form = models.ForeignKey(DoseForm, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='products')
    routes = models.ManyToManyField(Route, blank=True, related_name='products')
    release = models.CharField(max_length=16, choices=Release.choices, default=Release.UNKNOWN)
    manufacturer = models.ForeignKey(Manufacturer, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='products')
    marketing_holder = models.CharField(max_length=160, blank=True)
    country_of_manufacture = models.ForeignKey(Country, null=True, blank=True, on_delete=models.PROTECT,
                                               related_name='+')
    registration_country = models.ForeignKey(Country, null=True, blank=True, on_delete=models.PROTECT,
                                             related_name='+',
                                             help_text=gettext_lazy('Registration and prescription status apply to this country only.'))
    registration_number = models.CharField(max_length=60, blank=True)
    prescription_status = models.CharField(max_length=8, choices=RxStatus.choices, default=RxStatus.UNKNOWN)
    # Package: never part of the strength.
    package_text = models.CharField(max_length=80, blank=True, help_text=gettext_lazy('As published, e.g. 30 tablets.'))
    package_quantity = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    package_unit = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    data_updated_at = models.DateTimeField(help_text=gettext_lazy('When the source last reported this product.'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['brand_name', 'id']
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'],
                                               name='unique_product_per_source')]

    def __str__(self):
        return self.brand_name

    @property
    def is_demo(self):
        return self.source.is_demo

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    def refresh_search_key(self):
        parts = [self.brand_name]
        for item in self.ingredients.select_related('ingredient', 'ingredient__moiety'):
            parts.append(item.ingredient.name)
            parts.extend(n.name for n in item.ingredient.names.all())
            if item.ingredient.moiety_id:
                parts.append(item.ingredient.moiety.name)
        key = search_key(*parts)
        if key != self.search_key:
            MedicineProduct.objects.filter(pk=self.pk).update(search_key=key)
            self.search_key = key

    def save(self, *args, **kwargs):
        if not self.search_key:
            self.search_key = search_key(self.brand_name)
        super().save(*args, **kwargs)

    def characteristics_fingerprint(self):
        """Hash of the essential characteristics — used to warn a user whose
        confirmed link or saved comparison refers to data that changed."""
        data = {
            'status': self.status, 'form': self.dose_form.code if self.dose_form_id else None,
            'routes': sorted(r.code for r in self.routes.all()), 'release': self.release,
            'rx': self.prescription_status,
            'registration': self.registration_country.code if self.registration_country_id else None,
            'ingredients': sorted([i.ingredient_id, i.strength_text, str(i.numerator_value), i.numerator_unit,
                                   str(i.denominator_value), i.denominator_unit, i.basis]
                                  for i in self.ingredients.all()),
        }
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class ProductIngredient(models.Model):
    """One active ingredient line of a product. Several lines with the same
    ingredient are kept as they are (never merged silently)."""

    class Basis(models.TextChoices):
        AS_LISTED = 'as_listed', gettext_lazy('Strength of the substance as listed (e.g. the salt)')
        AS_MOIETY = 'as_moiety', gettext_lazy('Strength expressed as the active moiety')
        UNKNOWN = 'unknown', gettext_lazy('Not documented')

    product = models.ForeignKey(MedicineProduct, on_delete=models.CASCADE, related_name='ingredients')
    ingredient = models.ForeignKey(ActiveIngredient, on_delete=models.PROTECT, related_name='product_lines')
    position = models.PositiveSmallIntegerField(default=0)
    strength_text = models.CharField(max_length=80, help_text=gettext_lazy('As published, e.g. 250 mg/5 ml.'))
    numerator_value = models.DecimalField(max_digits=20, decimal_places=9, null=True, blank=True)
    numerator_unit = models.CharField(max_length=12, blank=True)
    denominator_value = models.DecimalField(max_digits=20, decimal_places=9, null=True, blank=True)
    denominator_unit = models.CharField(max_length=12, blank=True)
    basis = models.CharField(max_length=10, choices=Basis.choices, default=Basis.UNKNOWN)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return f'{self.ingredient} {self.strength_text}'


class ProductEvidence(models.Model):
    """What a source published about one attribute of a product, and whether
    that publication counts as verified. A source being official does not by
    itself verify every attribute."""

    class Attribute(models.TextChoices):
        COMPOSITION = 'composition', gettext_lazy('Active ingredients')
        STRENGTH = 'strength', gettext_lazy('Strength')
        DOSE_FORM = 'dose_form', gettext_lazy('Dosage form')
        ROUTE = 'route', gettext_lazy('Route of administration')
        RELEASE = 'release', gettext_lazy('Release')
        RX_STATUS = 'rx_status', gettext_lazy('Prescription status')
        REGISTRATION = 'registration', gettext_lazy('Registration')
        MANUFACTURER = 'manufacturer', gettext_lazy('Manufacturer')

    class Status(models.TextChoices):
        VERIFIED = 'verified', gettext_lazy('Verified')
        UNVERIFIED = 'unverified', gettext_lazy('Not verified')
        CONFLICTING = 'conflicting', gettext_lazy('Conflicting')

    product = models.ForeignKey(MedicineProduct, on_delete=models.CASCADE, related_name='evidence')
    attribute = models.CharField(max_length=14, choices=Attribute.choices)
    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='+')
    value_as_published = models.CharField(max_length=300)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UNVERIFIED)
    retrieved_at = models.DateTimeField()

    class Meta:
        ordering = ['attribute', '-retrieved_at', 'id']

    def clean(self):
        if self.status == self.Status.VERIFIED and self.source.is_demo:
            raise ValidationError(gettext('DEMO data can never be verified.'))


class SourceSyncRun(models.Model):
    class Mode(models.TextChoices):
        PARTIAL = 'partial', gettext_lazy('Partial update')
        COMPLETE = 'complete', gettext_lazy('Complete authoritative snapshot')

    class Result(models.TextChoices):
        OK = 'ok', gettext_lazy('Applied')
        VALIDATED = 'validated', gettext_lazy('Dry run (nothing saved)')
        FAILED = 'failed', gettext_lazy('Failed')

    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='sync_runs')
    adapter = models.CharField(max_length=20)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.PARTIAL)
    dry_run = models.BooleanField(default=False)
    result = models.CharField(max_length=10, choices=Result.choices, default=Result.OK)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    created = models.PositiveIntegerField(default=0)
    updated = models.PositiveIntegerField(default=0)
    unchanged = models.PositiveIntegerField(default=0)
    skipped_older = models.PositiveIntegerField(default=0)
    rejected = models.PositiveIntegerField(default=0)
    deactivated = models.PositiveIntegerField(default=0)
    errors = models.JSONField(default=list, blank=True, help_text=gettext_lazy('Record id and problem; no personal data.'))

    class Meta:
        ordering = ['-started_at', '-id']


# ---------------------------------------------------------------- per user

class ProductLink(models.Model):
    """The user's explicit, informational statement: "my medication / my
    prescribed item is this product". Changes nothing elsewhere."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='product_links')
    product = models.ForeignKey(MedicineProduct, on_delete=models.PROTECT, related_name='user_links')
    medication = models.ForeignKey('medicines.Medication', null=True, blank=True, on_delete=models.CASCADE,
                                   related_name='product_links')
    prescription_item = models.ForeignKey(PrescriptionItem, null=True, blank=True, on_delete=models.CASCADE,
                                          related_name='product_links')
    confirmed_at = models.DateTimeField()
    fingerprint = models.CharField(max_length=64, help_text=gettext_lazy('Product characteristics when confirmed.'))

    class Meta:
        ordering = ['-confirmed_at', '-id']
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(medication__isnull=False, prescription_item__isnull=True)
                           | models.Q(medication__isnull=True, prescription_item__isnull=False)),
                name='product_link_one_target'),
            models.UniqueConstraint(fields=['medication', 'product'], name='one_link_per_medication_product'),
            models.UniqueConstraint(fields=['prescription_item', 'product'], name='one_link_per_item_product'),
        ]

    @property
    def target_label(self):
        if self.medication_id:
            return self.medication.display_name
        item = self.prescription_item
        return f'{item.medicine_name} {item.strength}'.strip()

    @property
    def needs_reconfirmation(self):
        return (not self.product.is_active) or self.product.characteristics_fingerprint() != self.fingerprint


class SavedComparison(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='saved_comparisons')
    title = models.CharField(max_length=120, blank=True)
    products = models.ManyToManyField(MedicineProduct, related_name='+')
    product_order = models.JSONField(default=list)
    fingerprints = models.JSONField(default=dict, help_text=gettext_lazy('Product characteristics when saved.'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def ordered_products(self):
        by_id = {p.pk: p for p in self.products.select_related('source')}
        return [by_id[i] for i in self.product_order if i in by_id]

    def changed_products(self):
        return [p for p in self.ordered_products()
                if not p.is_active or p.characteristics_fingerprint() != self.fingerprints.get(str(p.pk))]
