"""Shared, offline import engine for medicine product data.

Input is a plain dict (the ``demo`` adapter builds it in code, the
``file_import`` adapter reads it from a JSON file):

    {"snapshot": "partial" | "complete",
     "catalog_source": "demo",                # optional: pharmacy catalogue source for links
     "ingredients":   [{"id", "name", "moiety", "names": [...], "codes": [...], "updated_at"}],
     "manufacturers": [{"id", "name", "country", "country_text"}],
     "products":      [{"id", "brand_name", "updated_at", "status", "dose_form", "routes", "release",
                        "manufacturer", "marketing_holder", "country_of_manufacture",
                        "registration_country", "registration_number", "prescription_status",
                        "package": {"text", "quantity", "unit"},
                        "ingredients": [{"ingredient", "strength_text", "numerator": {"value", "unit"},
                                         "denominator": {"value", "unit"} | null, "basis"}],
                        "evidence": [{"attribute", "value", "status", "retrieved_at"}],
                        "catalog_items": ["<pharmacy catalogue external id>", ...]}]}

Rules: every record is validated; invalid records are rejected (and
reported) without stopping the others; older data never overwrites newer
data; an identical repeat is "unchanged" (idempotent); DEMO and real data are
never mixed; products missing from a PARTIAL import are left alone — only a
"complete" snapshot deactivates them (never deletes). User records are never
touched.
"""

import datetime
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.accounts.models import Country
from apps.pharmacies.models import CatalogMedicine, DataSource

from .. import units
from ..models import (ActiveIngredient, DoseForm, IngredientCode, IngredientName, Manufacturer, MedicineProduct,
                      ProductEvidence, ProductIngredient, Route, SourceSyncRun)


class ImportRefused(Exception):
    """The whole run is not allowed (e.g. DEMO/real mixing)."""


class Invalid(ValueError):
    pass


@dataclass
class Stats:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_older: int = 0
    rejected: int = 0
    deactivated: int = 0
    errors: list = field(default_factory=list)

    def reject(self, record, problem):
        self.rejected += 1
        self.errors.append({'record': record, 'problem': str(problem)[:300]})


# ---------------------------------------------------------------- field validation

def _text(value, name, limit, required=False):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise Invalid(f'{name} must be text')
    value = value.strip()
    if required and not value:
        raise Invalid(f'{name} is required')
    if len(value) > limit:
        raise Invalid(f'{name} is longer than {limit} characters')
    return value


def _when(value, name):
    when = parse_datetime(value) if isinstance(value, str) else None
    if when is None:
        raise Invalid(f'{name} must be an ISO date-time, e.g. 2026-11-01T00:00:00Z')
    if timezone.is_naive(when):
        raise Invalid(f'{name} must include a time zone')
    if when > timezone.now() + datetime.timedelta(days=1):
        raise Invalid(f'{name} is in the future')
    return when


def _choice(value, choices, name, default=None):
    if value in (None, '') and default is not None:
        return default
    if value not in choices:
        raise Invalid(f'{name} "{value}" is not one of: {", ".join(choices)}')
    return value


def _country(code, name):
    if code in (None, ''):
        return None
    country = Country.objects.filter(code=str(code).upper()).first()
    if country is None:
        raise Invalid(f'{name} "{code}" is not a known country code')
    return country


def _strength(line, index):
    if not isinstance(line, dict):
        raise Invalid(f'ingredient line {index} must be an object')
    text = _text(line.get('strength_text'), f'ingredient line {index} strength_text', 80, required=True)
    num = line.get('numerator')
    if not isinstance(num, dict):
        raise Invalid(f'ingredient line {index}: numerator {{"value", "unit"}} is required')
    num_unit = units.canon(num.get('unit'))
    if num_unit not in units.NUMERATOR_UNITS:
        raise Invalid(f'ingredient line {index}: unit "{num.get("unit")}" is not allowed')
    try:
        num_value = units.parse_decimal(num.get('value'))
    except ValueError as exc:
        raise Invalid(f'ingredient line {index}: {exc}')
    den = line.get('denominator')
    den_value, den_unit = None, ''
    if den is not None:
        if not isinstance(den, dict):
            raise Invalid(f'ingredient line {index}: denominator must be an object or null')
        den_unit = units.canon(den.get('unit'))
        if den_unit not in units.DENOMINATOR_UNITS:
            raise Invalid(f'ingredient line {index}: denominator unit "{den.get("unit")}" is not allowed')
        try:
            den_value = units.parse_decimal(den.get('value', '1'))
        except ValueError as exc:
            raise Invalid(f'ingredient line {index} denominator: {exc}')
    basis = _choice(line.get('basis'), ProductIngredient.Basis.values, f'ingredient line {index} basis',
                    default=ProductIngredient.Basis.UNKNOWN)
    return {'strength_text': text, 'numerator_value': num_value, 'numerator_unit': num_unit,
            'denominator_value': den_value, 'denominator_unit': den_unit, 'basis': basis}


# ---------------------------------------------------------------- records

def _apply_ingredient(source, raw, stats, pending_moieties):
    ext = _text(raw.get('id'), 'id', 80, required=True)
    name = _text(raw.get('name'), 'name', 160, required=True)
    when = _when(raw.get('updated_at'), 'updated_at')
    names = raw.get('names') or []
    codes = raw.get('codes') or []
    if not isinstance(names, list) or not isinstance(codes, list):
        raise Invalid('names and codes must be lists')
    clean_names = [(_text(n.get('name'), 'names.name', 160, required=True), _text(n.get('language'), 'language', 8),
                    _choice(n.get('kind'), IngredientName.Kind.values, 'names.kind',
                            default=IngredientName.Kind.SYNONYM)) for n in names]
    clean_codes = [(_text(c.get('system'), 'codes.system', 20, required=True),
                    _text(c.get('code'), 'codes.code', 40, required=True)) for c in codes]
    existing = ActiveIngredient.objects.filter(source=source, external_id=ext).first()
    if existing is not None and existing.data_updated_at > when:
        stats.skipped_older += 1
        return
    if existing is not None and existing.data_updated_at == when:
        stats.unchanged += 1
        return
    ingredient = existing or ActiveIngredient(source=source, external_id=ext)
    ingredient.name, ingredient.data_updated_at = name, when
    ingredient.save()
    ingredient.names.all().delete()
    for n, lang, kind in clean_names:
        IngredientName.objects.create(ingredient=ingredient, name=n, language=lang, kind=kind)
    ingredient.codes.all().delete()
    for system, code in clean_codes:
        IngredientCode.objects.get_or_create(ingredient=ingredient, system=system, code=code)
    ingredient.save()       # refresh the search key with the names
    pending_moieties.append((ingredient, raw.get('moiety')))
    if existing is None:
        stats.created += 1
    else:
        stats.updated += 1


def _resolve_moiety(source, ingredient, moiety_id):
    if moiety_id in (None, ''):
        ingredient.moiety = None
    else:
        moiety = ActiveIngredient.objects.filter(source=source, external_id=str(moiety_id)).first()
        if moiety is None:
            raise Invalid(f'moiety "{moiety_id}" is not known')
        if moiety.pk == ingredient.pk:
            raise Invalid('an ingredient cannot be its own moiety')
        ingredient.moiety = moiety
    ingredient.full_clean(exclude=['source', 'search_key'])
    ingredient.save()


def _apply_manufacturer(source, raw, stats):
    ext = _text(raw.get('id'), 'id', 80, required=True)
    fields = {'name': _text(raw.get('name'), 'name', 160, required=True),
              'country': _country(raw.get('country'), 'country'),
              'country_text': _text(raw.get('country_text'), 'country_text', 80)}
    existing = Manufacturer.objects.filter(source=source, external_id=ext).first()
    if existing is not None and all(getattr(existing, k) == v for k, v in fields.items()):
        stats.unchanged += 1
        return
    manufacturer = existing or Manufacturer(source=source, external_id=ext)
    for key, value in fields.items():
        setattr(manufacturer, key, value)
    manufacturer.save()
    if existing is None:
        stats.created += 1
    else:
        stats.updated += 1


def _validate_product(source, raw):
    out = {'external_id': _text(raw.get('id'), 'id', 80, required=True),
           'brand_name': _text(raw.get('brand_name'), 'brand_name', 160, required=True),
           'data_updated_at': _when(raw.get('updated_at'), 'updated_at'),
           'status': _choice(raw.get('status'), MedicineProduct.Status.values, 'status',
                             default=MedicineProduct.Status.ACTIVE),
           'release': _choice(raw.get('release'), MedicineProduct.Release.values, 'release',
                              default=MedicineProduct.Release.UNKNOWN),
           'prescription_status': _choice(raw.get('prescription_status'), MedicineProduct.RxStatus.values,
                                          'prescription_status', default=MedicineProduct.RxStatus.UNKNOWN),
           'marketing_holder': _text(raw.get('marketing_holder'), 'marketing_holder', 160),
           'registration_number': _text(raw.get('registration_number'), 'registration_number', 60),
           'country_of_manufacture': _country(raw.get('country_of_manufacture'), 'country_of_manufacture'),
           'registration_country': _country(raw.get('registration_country'), 'registration_country')}
    if raw.get('prescription_status') not in (None, '', 'unknown') and not source.provides_rx_status \
            and not source.is_demo:
        raise Invalid('this source is not configured to provide prescription status')
    form = raw.get('dose_form')
    out['dose_form'] = None
    if form not in (None, ''):
        out['dose_form'] = DoseForm.objects.filter(code=form).first()
        if out['dose_form'] is None:
            raise Invalid(f'dose_form "{form}" is not in the dictionary')
    routes = raw.get('routes') or []
    if not isinstance(routes, list):
        raise Invalid('routes must be a list')
    out['routes'] = list(Route.objects.filter(code__in=routes))
    if len(out['routes']) != len(set(routes)):
        raise Invalid(f'unknown route in {routes}')
    if raw.get('manufacturer') not in (None, ''):
        out['manufacturer'] = Manufacturer.objects.filter(source=source, external_id=str(raw['manufacturer'])).first()
        if out['manufacturer'] is None:
            raise Invalid(f'manufacturer "{raw["manufacturer"]}" is not known')
    else:
        out['manufacturer'] = None
    package = raw.get('package') or {}
    if not isinstance(package, dict):
        raise Invalid('package must be an object')
    out['package_text'] = _text(package.get('text'), 'package.text', 80)
    out['package_unit'] = _text(package.get('unit'), 'package.unit', 20)
    out['package_quantity'] = None
    if package.get('quantity') not in (None, ''):
        try:
            out['package_quantity'] = units.parse_decimal(package['quantity'])
        except ValueError as exc:
            raise Invalid(f'package.quantity: {exc}')
    lines = raw.get('ingredients') or []
    if not isinstance(lines, list) or not lines:
        raise Invalid('at least one ingredient line is required')
    out['lines'] = []
    for index, line in enumerate(lines, start=1):
        clean = _strength(line, index)
        ingredient = ActiveIngredient.objects.filter(source=source, external_id=str(line.get('ingredient'))).first()
        if ingredient is None:
            raise Invalid(f'ingredient line {index}: ingredient "{line.get("ingredient")}" is not known')
        out['lines'].append({**clean, 'ingredient': ingredient, 'position': index - 1})
    out['evidence'] = []
    for ev in raw.get('evidence') or []:
        status = _choice(ev.get('status'), ProductEvidence.Status.values, 'evidence.status',
                         default=ProductEvidence.Status.UNVERIFIED)
        if status == ProductEvidence.Status.VERIFIED and source.is_demo:
            raise Invalid('DEMO data cannot be marked verified')
        out['evidence'].append({
            'attribute': _choice(ev.get('attribute'), ProductEvidence.Attribute.values, 'evidence.attribute'),
            'value_as_published': _text(ev.get('value'), 'evidence.value', 300, required=True),
            'status': status, 'retrieved_at': _when(ev.get('retrieved_at'), 'evidence.retrieved_at')})
    out['catalog_items'] = raw.get('catalog_items') or []
    if not isinstance(out['catalog_items'], list):
        raise Invalid('catalog_items must be a list')
    return out


SCALARS = ('brand_name', 'status', 'release', 'prescription_status', 'marketing_holder', 'registration_number',
           'country_of_manufacture', 'registration_country', 'dose_form', 'manufacturer', 'package_text',
           'package_unit', 'package_quantity', 'data_updated_at')


def _apply_product(source, data, stats, catalog_source):
    existing = MedicineProduct.objects.filter(source=source, external_id=data['external_id']).first()
    if existing is not None and existing.data_updated_at > data['data_updated_at']:
        stats.skipped_older += 1
        return existing
    if existing is not None and existing.data_updated_at == data['data_updated_at']:
        stats.unchanged += 1
        _link_catalog(existing, data['catalog_items'], catalog_source, stats)
        return existing
    product = existing or MedicineProduct(source=source, external_id=data['external_id'])
    for key in SCALARS:
        setattr(product, key, data[key])
    product.full_clean(exclude=['source', 'search_key'], validate_unique=False)
    product.save()
    product.routes.set(data['routes'])
    product.ingredients.all().delete()
    for line in data['lines']:
        ProductIngredient.objects.create(product=product, **line)
    product.evidence.all().delete()
    for ev in data['evidence']:
        ProductEvidence.objects.create(product=product, source=source, **ev)
    product.refresh_search_key()
    _link_catalog(product, data['catalog_items'], catalog_source, stats)
    if existing is None:
        stats.created += 1
    else:
        stats.updated += 1
    return product


def _link_catalog(product, external_ids, catalog_source, stats):
    """Pharmacy catalogue items are linked only through explicit, stable ids."""
    for ext in external_ids:
        item = CatalogMedicine.objects.filter(source=catalog_source, external_id=str(ext)).first() \
            if catalog_source else None
        if item is None:
            stats.errors.append({'record': f'product:{product.external_id}',
                                 'problem': f'pharmacy catalogue item "{ext}" not found — not linked'})
            continue
        if item.source.is_demo != product.is_demo:
            stats.errors.append({'record': f'product:{product.external_id}',
                                 'problem': f'catalogue item "{ext}": DEMO and real data are not mixed'})
            continue
        if item.product_id != product.pk:
            CatalogMedicine.objects.filter(pk=item.pk).update(product=product)


# ---------------------------------------------------------------- run

def run_import(source, payload, *, adapter, dry_run=False):
    """Validate and apply ``payload`` for ``source``; always returns a SourceSyncRun."""
    if not isinstance(source, DataSource) or not source.provides_product_data:
        raise ImportRefused('This source is not configured to provide medicine product data.')
    if adapter == 'demo' and not source.is_demo:
        raise ImportRefused('The DEMO adapter can only write to a DEMO source.')
    if adapter != 'demo' and source.is_demo:
        raise ImportRefused('Real imports cannot write to a DEMO source.')
    if not isinstance(payload, dict):
        raise ImportRefused('The import must be a JSON object.')
    mode = payload.get('snapshot', SourceSyncRun.Mode.PARTIAL)
    if mode not in SourceSyncRun.Mode.values:
        raise ImportRefused('"snapshot" must be "partial" or "complete".')
    catalog_source = None
    if payload.get('catalog_source'):
        catalog_source = DataSource.objects.filter(code=payload['catalog_source']).first()
        if catalog_source is None or catalog_source.is_demo != source.is_demo:
            raise ImportRefused('catalog_source must be an existing source of the same kind (DEMO or real).')
    stats = Stats()
    started = timezone.now()
    result = SourceSyncRun.Result.VALIDATED if dry_run else SourceSyncRun.Result.OK
    try:
        with transaction.atomic():
            _apply_all(source, payload, stats, mode, catalog_source)
            if dry_run:
                transaction.set_rollback(True)
            else:
                source.last_synced_at = timezone.now()
                source.save(update_fields=['last_synced_at'])
    except Exception as exc:  # unexpected: nothing applied, recorded without data
        result = SourceSyncRun.Result.FAILED
        stats.errors.append({'record': '-', 'problem': f'{type(exc).__name__}: import stopped, nothing saved'})
    return SourceSyncRun.objects.create(
        source=source, adapter=adapter, mode=mode, dry_run=dry_run, result=result, started_at=started,
        finished_at=timezone.now(), created=stats.created, updated=stats.updated, unchanged=stats.unchanged,
        skipped_older=stats.skipped_older, rejected=stats.rejected, deactivated=stats.deactivated,
        errors=stats.errors[:500])


def _record(kind, raw):
    return f'{kind}:{raw.get("id") if isinstance(raw, dict) else "?"}'


def _apply_all(source, payload, stats, mode, catalog_source):
    pending = []
    for raw in payload.get('ingredients') or []:
        try:
            with transaction.atomic():
                if not isinstance(raw, dict):
                    raise Invalid('must be an object')
                _apply_ingredient(source, raw, stats, pending)
        except (Invalid, ValidationError) as exc:
            stats.reject(_record('ingredient', raw), exc)
    for ingredient, moiety_id in pending:
        try:
            with transaction.atomic():
                _resolve_moiety(source, ingredient, moiety_id)
        except (Invalid, ValidationError) as exc:
            stats.reject(f'ingredient:{ingredient.external_id}', exc)
    for raw in payload.get('manufacturers') or []:
        try:
            with transaction.atomic():
                if not isinstance(raw, dict):
                    raise Invalid('must be an object')
                _apply_manufacturer(source, raw, stats)
        except (Invalid, ValidationError) as exc:
            stats.reject(_record('manufacturer', raw), exc)
    seen = set()
    for raw in payload.get('products') or []:
        if isinstance(raw, dict) and raw.get('id'):
            seen.add(str(raw['id']))
        try:
            with transaction.atomic():
                if not isinstance(raw, dict):
                    raise Invalid('must be an object')
                _apply_product(source, _validate_product(source, raw), stats, catalog_source)
        except (Invalid, ValidationError) as exc:
            stats.reject(_record('product', raw), exc)
    if mode == SourceSyncRun.Mode.COMPLETE:
        # Only an explicit complete snapshot may deactivate products it no longer lists.
        stats.deactivated = (MedicineProduct.objects.filter(source=source, status=MedicineProduct.Status.ACTIVE)
                             .exclude(external_id__in=seen).update(status=MedicineProduct.Status.INACTIVE,
                                                                   updated_at=timezone.now()))
