"""Deterministic comparison of medicine products. No AI, no ranking.

For a reference product R and another product C each dimension is
``same`` / ``different`` / ``unknown`` / ``not_comparable`` / ``conflicting``.
Missing, unknown, not comparable or conflicting data never count as a match.

The result is a FACT grouping, not advice:
* products with a different set of active moieties are not candidates at all;
* "matching documented characteristics" needs every dimension ``same`` and
  every compared attribute verified (real data) — DEMO data can only reach the
  separate "same characteristics in DEMO data (not verified)" group;
* even then nothing is called equivalent or interchangeable, and products are
  ordered by name, never by suitability or price.
"""

from collections import Counter
from dataclasses import dataclass, field

from . import units
from .models import MedicineProduct, ProductEvidence
from django.utils.translation import gettext, gettext_lazy

SAME, DIFFERENT, UNKNOWN, NOT_COMPARABLE, CONFLICTING = (
    'same', 'different', 'unknown', 'not_comparable', 'conflicting')
STATUS_LABELS = {SAME: gettext_lazy('Same'), DIFFERENT: gettext_lazy('Different'), UNKNOWN: gettext_lazy('Not documented'),
                 NOT_COMPARABLE: gettext_lazy('Cannot be compared'), CONFLICTING: gettext_lazy('Sources disagree')}
MATCH_ATTRIBUTES = ('composition', 'strength', 'dose_form', 'route', 'release')

GROUPS = [
    ('matching', gettext_lazy('Matching documented characteristics'),
     gettext_lazy('Same active ingredients (and salts), strength, dosage form, route, release and registration country — '
     'all confirmed by a verified source. This is not a statement of therapeutic equivalence.')),
    ('matching_demo', gettext_lazy('Same characteristics in DEMO data (not verified)'),
     gettext_lazy('Fictional DEMO products whose DEMO characteristics are the same. Not real, not verified.')),
    ('different_strength', gettext_lazy('Different strength or concentration'), ''),
    ('different_salt', gettext_lazy('Same active moiety, different salt or ester'), ''),
    ('different_form', gettext_lazy('Different dosage form'), ''),
    ('different_route', gettext_lazy('Different route of administration'), ''),
    ('different_release', gettext_lazy('Different release mechanism'), ''),
    ('different_registration', gettext_lazy('Registered in another country'), ''),
    ('insufficient', gettext_lazy('Insufficient verified information'),
     gettext_lazy('At least one characteristic is missing, not verified or reported differently by sources.')),
]
GROUP_LABELS = {key: label for key, label, _ in GROUPS}
# Which known difference decides the group (most fundamental first).
DIFFERENCE_ORDER = [('route', 'different_route'), ('dose_form', 'different_form'),
                    ('release', 'different_release'), ('strength', 'different_strength'),
                    ('salt', 'different_salt'), ('jurisdiction', 'different_registration')]


@dataclass
class Dimension:
    key: str
    label: str
    status: str
    reference: str = ''
    other: str = ''
    note: str = ''

    @property
    def status_label(self):
        return STATUS_LABELS[self.status]


@dataclass
class Comparison:
    product: MedicineProduct
    dimensions: list = field(default_factory=list)
    group: str = ''

    @property
    def group_label(self):
        return GROUP_LABELS.get(self.group, 'Different active ingredients')

    def dim(self, key):
        return next(d for d in self.dimensions if d.key == key)

    @property
    def differences(self):
        return [d for d in self.dimensions if d.status != SAME]


# ---------------------------------------------------------------- evidence

def _value_key(text):
    return ' '.join((text or '').casefold().split())


def has_value(product, attribute):
    lines = list(product.ingredients.all())
    return {
        'composition': bool(lines),
        'strength': bool(lines) and all(units.strength_kind(line) is not None for line in lines),
        'dose_form': product.dose_form_id is not None,
        'route': bool(list(product.routes.all())),
        'release': product.release != MedicineProduct.Release.UNKNOWN,
        'rx_status': product.prescription_status != MedicineProduct.RxStatus.UNKNOWN,
        'registration': product.registration_country_id is not None,
        'manufacturer': product.manufacturer_id is not None,
    }[attribute]


def attribute_status(product, attribute):
    """'verified' | 'demo' | 'unverified' | 'conflicting' | 'missing'."""
    rows = [e for e in product.evidence.all() if e.attribute == attribute]
    if any(e.status == ProductEvidence.Status.CONFLICTING for e in rows) or \
            len({_value_key(e.value_as_published) for e in rows}) > 1:
        return 'conflicting'
    if not has_value(product, attribute):
        return 'missing'
    if product.is_demo:
        return 'demo'           # documented in DEMO data — never "verified"
    if any(e.status == ProductEvidence.Status.VERIFIED and not e.source.is_demo for e in rows):
        if attribute == 'rx_status':
            # Valid only from a source for the product's registration country.
            if not any(e.status == ProductEvidence.Status.VERIFIED and e.source.jurisdiction_id
                       and e.source.jurisdiction_id == product.registration_country_id for e in rows):
                return 'unverified'
        return 'verified'
    return 'unverified'


def prescription_status(product, user_country=None):
    """What may be said about the prescription status, for which country."""
    state = attribute_status(product, 'rx_status')
    country = product.registration_country
    out = {'state': state, 'value': None, 'label': gettext('Not documented'), 'country': country.name if country else None,
           'note': ''}
    if state == 'verified':
        out['value'] = product.prescription_status
        out['label'] = product.get_prescription_status_display()
        if user_country is not None and country is not None and user_country.pk != country.pk:
            out['note'] = (gettext('This status applies in {name}. It is not known for {name2}.').format(name=country.name, name2=user_country.name))
    elif state == 'demo':
        out['label'] = gettext('DEMO value: {get_prescription_status_display} — not verified').format(get_prescription_status_display=product.get_prescription_status_display())
    elif state == 'conflicting':
        out['label'] = gettext('Sources disagree — not shown')
    elif state == 'unverified':
        out['label'] = gettext('Not verified')
    return out


# ---------------------------------------------------------------- dimensions

def _lines(product):
    return list(product.ingredients.all())


def _composition(ref_lines, other_lines):
    ref_moieties = Counter(line.ingredient.active_moiety.pk for line in ref_lines)
    other_moieties = Counter(line.ingredient.active_moiety.pk for line in other_lines)
    names = lambda lines: ' + '.join(sorted(line.ingredient.active_moiety.name for line in lines)) or '—'
    if not ref_lines or not other_lines:
        return Dimension('composition', gettext('Active ingredients'), UNKNOWN, names(ref_lines), names(other_lines))
    if set(ref_moieties) != set(other_moieties):
        return Dimension('composition', gettext('Active ingredients'), DIFFERENT, names(ref_lines), names(other_lines))
    if any(n > 1 for n in ref_moieties.values()) or any(n > 1 for n in other_moieties.values()):
        return Dimension('composition', gettext('Active ingredients'), UNKNOWN, names(ref_lines), names(other_lines),
                         gettext('A source lists the same active ingredient more than once; the lines are kept as '
                         'published and not merged, so they cannot be compared.'))
    return Dimension('composition', gettext('Active ingredients'), SAME, names(ref_lines), names(other_lines))


def _salt(ref_lines, other_lines):
    names = lambda lines: ' + '.join(sorted(line.ingredient.name for line in lines)) or '—'
    if Counter(line.ingredient_id for line in ref_lines) == Counter(line.ingredient_id for line in other_lines):
        return Dimension('salt', gettext('Exact substance (salt / ester)'), SAME, names(ref_lines), names(other_lines))
    return Dimension('salt', gettext('Exact substance (salt / ester)'), DIFFERENT, names(ref_lines), names(other_lines))


def _strength_pair(a, b):
    """Status for two lines of the same active moiety."""
    if a.basis == 'unknown' or b.basis == 'unknown':
        return UNKNOWN, gettext('The strength basis (salt or active moiety) is not documented.')
    if a.ingredient_id != b.ingredient_id and not (a.basis == b.basis == 'as_moiety'):
        return NOT_COMPARABLE, (gettext('The strengths refer to different substances (different salts), not to the '
                                'same active moiety.'))
    if a.basis != b.basis:
        return NOT_COMPARABLE, gettext('One strength is given for the salt and the other for the active moiety.')
    na, nb = units.normalised_strength(a), units.normalised_strength(b)
    if na is None or nb is None:
        return UNKNOWN, gettext('A strength or its unit is not documented.')
    if na[0] != nb[0]:
        return NOT_COMPARABLE, (gettext('A strength per unit (e.g. per tablet) is not compared with a concentration '
                                '(e.g. per millilitre).'))
    if na[1] != nb[1]:
        return NOT_COMPARABLE, gettext('The strengths use different kinds of units (e.g. IU and mg are never converted).')
    if na[2] != nb[2]:
        return NOT_COMPARABLE, gettext('The concentrations are per different quantities (e.g. per mL and per g).')
    return (SAME, '') if na[3] == nb[3] else (DIFFERENT, '')


def _strength(ref_lines, other_lines, composition):
    text = lambda lines: '; '.join(f'{line.ingredient.name} {line.strength_text}' for line in lines) or '—'
    if composition.status != SAME:
        return Dimension('strength', gettext('Strength / concentration'), UNKNOWN, text(ref_lines), text(other_lines),
                         composition.note)
    by_moiety = {line.ingredient.active_moiety.pk: line for line in other_lines}
    statuses, notes = [], []
    for line in ref_lines:
        status, note = _strength_pair(line, by_moiety[line.ingredient.active_moiety.pk])
        statuses.append(status)
        if note:
            notes.append(note)
    for status in (DIFFERENT, NOT_COMPARABLE, UNKNOWN):
        if status in statuses:
            return Dimension('strength', gettext('Strength / concentration'), status, text(ref_lines), text(other_lines),
                             ' '.join(dict.fromkeys(notes)))
    return Dimension('strength', gettext('Strength / concentration'), SAME, text(ref_lines), text(other_lines))


def _simple(key, label, a, b, a_text, b_text):
    if a is None or b is None:
        return Dimension(key, label, UNKNOWN, a_text or gettext('Not documented'), b_text or gettext('Not documented'))
    return Dimension(key, label, SAME if a == b else DIFFERENT, a_text, b_text)


def _routes(product):
    routes = sorted(product.routes.all(), key=lambda r: r.code)
    return (frozenset(r.code for r in routes) or None), ', '.join(r.name for r in routes)


def _verification(ref, other):
    statuses = [attribute_status(p, a) for p in (ref, other) for a in MATCH_ATTRIBUTES]
    if 'conflicting' in statuses:
        return Dimension('verification', gettext('Verification'), CONFLICTING, note=gettext('Sources report a characteristic '
                         'differently.'))
    if 'missing' in statuses:
        return Dimension('verification', gettext('Verification'), UNKNOWN, note=gettext('A characteristic is not documented.'))
    if all(s == 'verified' for s in statuses):
        return Dimension('verification', gettext('Verification'), SAME, gettext('Verified'), gettext('Verified'))
    if all(s == 'demo' for s in statuses):
        return Dimension('verification', gettext('Verification'), SAME, gettext('DEMO (not verified)'), gettext('DEMO (not verified)'))
    return Dimension('verification', gettext('Verification'), UNKNOWN, note=gettext('Not every characteristic is verified.'))


def compare(ref, other):
    ref_lines, other_lines = _lines(ref), _lines(other)
    composition = _composition(ref_lines, other_lines)
    dims = [composition]
    dims.append(_salt(ref_lines, other_lines) if composition.status == SAME else
                Dimension('salt', gettext('Exact substance (salt / ester)'), UNKNOWN))
    dims.append(_strength(ref_lines, other_lines, composition))
    dims.append(_simple('dose_form', gettext('Dosage form'), ref.dose_form_id, other.dose_form_id,
                        ref.dose_form.name if ref.dose_form_id else '', other.dose_form.name if other.dose_form_id else ''))
    (ra, rt), (oa, ot) = _routes(ref), _routes(other)
    dims.append(_simple('route', gettext('Route of administration'), ra, oa, rt, ot))
    unknown = MedicineProduct.Release.UNKNOWN
    dims.append(_simple('release', gettext('Release'), None if ref.release == unknown else ref.release,
                        None if other.release == unknown else other.release,
                        ref.get_release_display(), other.get_release_display()))
    dims.append(_simple('jurisdiction', gettext('Registration country'), ref.registration_country_id,
                        other.registration_country_id,
                        ref.registration_country.name if ref.registration_country_id else '',
                        other.registration_country.name if other.registration_country_id else ''))
    verification = _verification(ref, other)
    dims.append(verification)
    result = Comparison(product=other, dimensions=dims)
    result.group = _group(result, ref, other)
    return result


def _group(result, ref, other):
    if result.dim('composition').status == DIFFERENT:
        return 'other_composition'
    for key, group in DIFFERENCE_ORDER:
        if result.dim(key).status == DIFFERENT:
            return group
    if any(d.status != SAME for d in result.dimensions):
        return 'insufficient'
    if ref.is_demo or other.is_demo:
        return 'matching_demo' if ref.is_demo and other.is_demo else 'insufficient'
    return 'matching'


# ---------------------------------------------------------------- queries

def with_details(qs):
    return qs.select_related('source', 'dose_form', 'manufacturer', 'registration_country',
                             'country_of_manufacture').prefetch_related(
        'routes', 'ingredients__ingredient__moiety', 'evidence__source')


def _moieties(product):
    return {line.ingredient.active_moiety.pk for line in product.ingredients.all()}


def candidates(ref):
    """Active products of the same data class (DEMO only with DEMO, real only
    with real) whose set of active moieties is exactly the same. Different
    compositions are never candidates."""
    from django.db.models import Q

    from apps.pharmacies.models import DataSource

    from .models import ActiveIngredient
    moieties = _moieties(ref)
    if not moieties:
        return []
    qs = MedicineProduct.objects.filter(status=MedicineProduct.Status.ACTIVE).exclude(pk=ref.pk)
    qs = qs.filter(source__kind=DataSource.Kind.DEMO) if ref.is_demo else qs.exclude(source__kind=DataSource.Kind.DEMO)
    related = ActiveIngredient.objects.filter(Q(pk__in=moieties) | Q(moiety__in=moieties))
    qs = qs.filter(ingredients__ingredient__in=related).distinct()
    return [product for product in with_details(qs) if _moieties(product) == moieties]


def matches(ref):
    """{'groups': [(key, label, description, [Comparison…])…]} in fixed group
    order; inside a group by name. Never ranked by suitability or price."""
    comparisons = [compare(ref, product) for product in candidates(ref)]
    groups = []
    for key, label, description in GROUPS:
        items = sorted((c for c in comparisons if c.group == key), key=lambda c: c.product.brand_name.casefold())
        if items:
            groups.append({'key': key, 'label': label, 'description': description, 'items': items})
    return {'groups': groups, 'count': len(comparisons)}
