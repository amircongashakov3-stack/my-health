"""Medicine Alternatives workflows shared by web views and the REST API.

Read-only towards prescriptions, medications, schedules, reminders and stock:
nothing in this module writes to them."""

import re
from decimal import Decimal

from django import forms
from django.db import transaction
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.medicines.models import Medication
from apps.pharmacies import services as pharmacy_services
from apps.pharmacies.models import DataSource
from apps.prescriptions.models import Prescription, PrescriptionItem

from . import compare, units
from .models import DoseForm, MedicineProduct, ProductLink, Route, SavedComparison, search_key
from django.utils.translation import gettext, gettext_lazy

MAX_COMPARE = 4


# ---------------------------------------------------------------- search

class SearchForm(forms.Form):
    """Strict filter validation (web and API)."""

    q = forms.CharField(required=False, max_length=120, strip=True)
    form = forms.ChoiceField(required=False)
    route = forms.ChoiceField(required=False)
    release = forms.ChoiceField(required=False, choices=[('', gettext_lazy('Any'))] + list(MedicineProduct.Release.choices))
    rx_status = forms.ChoiceField(required=False, choices=[('', gettext_lazy('Any')), ('rx', gettext_lazy('Prescription only (verified)')),
                                                           ('otc', gettext_lazy('Without prescription (verified)'))])
    country = forms.ChoiceField(required=False)
    manufacturer = forms.CharField(required=False, max_length=80, strip=True)
    strength = forms.CharField(required=False, max_length=40, strip=True,
                               help_text=gettext_lazy('e.g. 500 mg or 120 mg/5 ml'))
    include_inactive = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['form'].choices = [('', gettext('Any'))] + [(f.code, f.name) for f in DoseForm.objects.all()]
        self.fields['route'].choices = [('', gettext('Any'))] + [(r.code, r.name) for r in Route.objects.all()]
        from apps.accounts.models import Country
        self.fields['country'].choices = [('', gettext('Any'))] + [(c.code, c.name) for c in Country.objects.all()]
        for name, field in self.fields.items():
            if isinstance(field, forms.ChoiceField):
                field.widget.attrs['class'] = 'input input--select'
            elif not isinstance(field, forms.BooleanField):
                field.widget.attrs['class'] = 'input'
        self.fields['q'].widget.attrs['placeholder'] = gettext('e.g. paracetamol, amlodipine + valsartan')
        self.fields['strength'].widget.attrs['placeholder'] = gettext('e.g. 500 mg')

    def clean_strength(self):
        text = self.cleaned_data.get('strength')
        if not text:
            return None
        parsed = parse_strength_query(text)
        if parsed is None:
            raise forms.ValidationError(gettext('Write a strength like "500 mg" or "120 mg/5 ml" (a dot for decimals).'))
        return parsed


STRENGTH_RE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*([a-zA-Zµμ%]+)\s*(?:/\s*(\d+(?:\.\d+)?)?\s*([a-zA-Zµμ]+))?\s*$')


def parse_strength_query(text):
    match = STRENGTH_RE.match(text or '')
    if not match:
        return None
    num_value, num_unit, den_value, den_unit = match.groups()
    if units.canon(num_unit) not in units.NUMERATOR_UNITS:
        return None
    if den_unit and units.canon(den_unit) not in units.DENOMINATOR_UNITS:
        return None

    class Line:  # duck-typed like ProductIngredient for units.normalised_strength
        numerator_value = Decimal(num_value)
        numerator_unit = units.canon(num_unit)
        denominator_value = Decimal(den_value) if den_value else (Decimal('1') if den_unit else None)
        denominator_unit = units.canon(den_unit) if den_unit else ''
    return units.normalised_strength(Line)


def _terms(q):
    """'amlodipine + valsartan' or 'amlodipine, valsartan' → two terms (all must match)."""
    return [search_key(t) for t in re.split(r'\s*[+,]\s*', q or '') if t.strip()][:5]


def search(data):
    """(form, list of products). ``form.errors`` set when a filter is invalid."""
    form = SearchForm(data)
    if not form.is_valid():
        return form, []
    c = form.cleaned_data
    qs = MedicineProduct.objects.all()
    if not c['include_inactive']:
        qs = qs.filter(status=MedicineProduct.Status.ACTIVE)
    for term in _terms(c['q']):
        qs = qs.filter(search_key__contains=term)
    if c['form']:
        qs = qs.filter(dose_form__code=c['form'])
    if c['route']:
        qs = qs.filter(routes__code=c['route'])
    if c['release']:
        qs = qs.filter(release=c['release'])
    if c['country']:
        qs = qs.filter(registration_country__code=c['country'])
    if c['manufacturer']:
        qs = qs.filter(manufacturer__search_key__contains=search_key(c['manufacturer']))
    products = list(compare.with_details(qs.distinct())[:500])
    if c['strength'] is not None:
        products = [p for p in products if any(units.normalised_strength(line) == c['strength']
                                               for line in p.ingredients.all())]
    if c['rx_status']:
        products = [p for p in products if compare.prescription_status(p)['state'] == 'verified'
                    and p.prescription_status == c['rx_status']]
    return form, products


# ---------------------------------------------------------------- product facts

def get_product(pk, include_inactive=True):
    qs = compare.with_details(MedicineProduct.objects.filter(pk=pk))
    return qs.first()


def facts(product, user=None):
    """Each characteristic with its value and verification state."""
    rows = []
    for attribute, label, value in (
            ('composition', gettext('Active ingredients'), ' + '.join(line.ingredient.name for line in product.ingredients.all())),
            ('strength', gettext('Strength'), '; '.join(line.strength_text for line in product.ingredients.all())),
            ('dose_form', gettext('Dosage form'), product.dose_form.name if product.dose_form_id else ''),
            ('route', gettext('Route of administration'), ', '.join(r.name for r in product.routes.all())),
            ('release', gettext('Release'), '' if product.release == 'unknown' else product.get_release_display()),
            ('registration', gettext('Registration'), _registration_text(product)),
            ('manufacturer', gettext('Manufacturer'), _manufacturer_text(product))):
        rows.append({'attribute': attribute, 'label': label, 'value': value or gettext('Not documented'),
                     'state': compare.attribute_status(product, attribute)})
    return rows


def _registration_text(product):
    if not product.registration_country_id:
        return ''
    number = f' · {product.registration_number}' if product.registration_number else ''
    return f'{product.registration_country.name}{number}'


def _manufacturer_text(product):
    if not product.manufacturer_id:
        return ''
    m = product.manufacturer
    country = m.country.name if m.country_id else m.country_text
    return f'{m.name}{f" ({country})" if country else ""}'


def user_country(user):
    city = getattr(user, 'city', None)
    return city.country if city is not None else None


# ---------------------------------------------------------------- pharmacy offers (reused)

def offers(user, product):
    """Offers in the user's city for the pharmacy catalogue items explicitly
    linked to this product. Raises pharmacy_services.CityRequired."""
    pharmacy_services.user_city(user)
    items = product.catalog_items.filter(is_active=True)
    qs = pharmacy_services.offers_in_city(user).filter(medicine__in=items)
    # DEMO and real data are never mixed.
    qs = qs.filter(source__kind=DataSource.Kind.DEMO) if product.is_demo else qs.exclude(source__kind=DataSource.Kind.DEMO)
    return list(qs.order_by(*pharmacy_services.currency_first(user), 'price', 'id')
                .select_related('pharmacy', 'medicine', 'source'))


# ---------------------------------------------------------------- side-by-side

class CompareError(ValueError):
    pass


def parse_ids(raw):
    ids = []
    for part in str(raw or '').split(','):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise CompareError(gettext('Product ids must be numbers.'))
        if int(part) not in ids:
            ids.append(int(part))
    if len(ids) < 2:
        raise CompareError(gettext('Choose at least two different products.'))
    if len(ids) > MAX_COMPARE:
        raise CompareError(gettext('At most {MAX_COMPARE} products can be compared.').format(MAX_COMPARE=MAX_COMPARE))
    return ids


def side_by_side(ids):
    by_id = {p.pk: p for p in compare.with_details(MedicineProduct.objects.filter(pk__in=ids))}
    if len(by_id) != len(ids):
        raise CompareError(gettext('A product was not found.'))
    products = [by_id[i] for i in ids]
    if len({p.is_demo for p in products}) > 1:
        raise CompareError(gettext('DEMO products cannot be compared with real products.'))
    reference = products[0]
    comparisons = [None] + [compare.compare(reference, p) for p in products[1:]]
    keys = [d.key for d in compare.compare(reference, reference).dimensions]
    rows = []
    for key in keys:
        cells = []
        label = ''
        for product, comparison in zip(products, comparisons):
            if comparison is None:
                dim = compare.compare(reference, reference).dim(key)
                cells.append({'value': dim.reference or '—', 'status': None})
            else:
                dim = comparison.dim(key)
                cells.append({'value': dim.other or '—', 'status': dim.status, 'status_label': dim.status_label,
                              'note': dim.note})
            label = dim.label
        rows.append({'key': key, 'label': label, 'cells': cells})
    return {'products': products, 'rows': rows,
            'groups': [None] + [{'key': c.group, 'label': c.group_label} for c in comparisons[1:]]}


# ---------------------------------------------------------------- personal links

class LinkError(ValueError):
    pass


def own_medication(user, pk):
    return Medication.objects.filter(pk=pk, user=user).first()


def own_confirmed_item(user, pk):
    """A prescription item of the user's CONFIRMED prescription (drafts refused)."""
    return (PrescriptionItem.objects.filter(pk=pk, prescription__user=user,
                                            prescription__status=Prescription.Status.CONFIRMED, verified=True)
            .select_related('prescription').first())


def target_text(medication=None, item=None):
    if medication is not None:
        return medication.name, medication.strength, medication.form
    return item.medicine_name, item.strength, item.form


@transaction.atomic
def create_link(user, product, *, medication=None, item=None, confirm=False, request=None):
    """Informational link — explicit confirmation required; changes nothing else."""
    if not confirm:
        raise LinkError(gettext('Confirm that this is the product you have or were prescribed.'))
    if (medication is None) == (item is None):
        raise LinkError(gettext('Choose one medication or one prescription item.'))
    if medication is not None and medication.user_id != user.pk:
        raise LinkError(gettext('Not your medication.'))
    if item is not None and own_confirmed_item(user, item.pk) is None:
        raise LinkError(gettext('Only items of your confirmed prescriptions can be linked.'))
    if not product.is_active:
        raise LinkError(gettext('This product is not active and cannot be linked.'))
    link, _ = ProductLink.objects.update_or_create(
        user=user, product=product, medication=medication, prescription_item=item,
        defaults={'confirmed_at': timezone.now(), 'fingerprint': product.characteristics_fingerprint()})
    log_action(AuditLog.Action.PRODUCT_LINK, request=request, user=user, link=link.pk, product=product.pk,
               step='confirm')
    return link


def reconfirm_link(user, link, request=None):
    if link.user_id != user.pk:
        raise LinkError(gettext('Not your link.'))
    if not link.product.is_active:
        raise LinkError(gettext('This product is no longer active; remove the link instead.'))
    link.confirmed_at = timezone.now()
    link.fingerprint = link.product.characteristics_fingerprint()
    link.save(update_fields=['confirmed_at', 'fingerprint'])
    log_action(AuditLog.Action.PRODUCT_LINK, request=request, user=user, link=link.pk, step='reconfirm')


def delete_link(user, link, request=None):
    if link.user_id != user.pk:
        raise LinkError(gettext('Not your link.'))
    pk = link.pk
    link.delete()
    log_action(AuditLog.Action.PRODUCT_LINK, request=request, user=user, link=pk, step='delete')


def links_for(user):
    return (ProductLink.objects.filter(user=user)
            .select_related('product__source', 'medication', 'prescription_item__prescription')
            .prefetch_related('product__routes', 'product__ingredients'))


def my_medicines(user):
    """The user's medications and confirmed prescription items (read only)."""
    return {
        'medications': list(Medication.objects.filter(user=user).order_by('name')),
        'items': list(PrescriptionItem.objects.filter(prescription__user=user, verified=True,
                                                      prescription__status=Prescription.Status.CONFIRMED)
                      .exclude(medicine_name='').select_related('prescription').order_by('medicine_name')),
    }


# ---------------------------------------------------------------- saved comparisons

def save_comparison(user, ids, title='', request=None):
    data = side_by_side(ids)          # validates count, existence and DEMO mixing
    saved = SavedComparison.objects.create(
        user=user, title=(title or '').strip()[:120] or ' vs '.join(p.brand_name for p in data['products'])[:120],
        product_order=ids, fingerprints={str(p.pk): p.characteristics_fingerprint() for p in data['products']})
    saved.products.set(data['products'])
    log_action(AuditLog.Action.COMPARISON_SAVE, request=request, user=user, comparison=saved.pk, products=len(ids))
    return saved


def delete_comparison(user, saved, request=None):
    if saved.user_id != user.pk:
        raise CompareError(gettext('Not your comparison.'))
    pk = saved.pk
    saved.delete()
    log_action(AuditLog.Action.COMPARISON_SAVE, request=request, user=user, comparison=pk, step='delete')


def no_city(user):
    return getattr(user, 'city_id', None) is None



