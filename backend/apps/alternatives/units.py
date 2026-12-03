"""Strength units and exact conversions (Decimal only).

* Mass: g, mg, µg (mcg, ug), ng — exact powers of ten.
* Volume: L, mL, µL — exact.
* IU / unit / mmol / % are their own dimensions: never converted to mass.
* Per-unit denominators (tablet, capsule, dose …) are a "count": a strength
  per tablet is never compared with a concentration per millilitre.
"""

from decimal import Decimal, InvalidOperation
from django.utils.translation import gettext

MASS = {'g': Decimal('1000'), 'mg': Decimal('1'), 'µg': Decimal('0.001'), 'mcg': Decimal('0.001'),
        'ug': Decimal('0.001'), 'μg': Decimal('0.001'), 'ng': Decimal('0.000001')}
VOLUME = {'l': Decimal('1000'), 'ml': Decimal('1'), 'µl': Decimal('0.001'), 'ul': Decimal('0.001')}
OWN = {'iu': 'iu', 'unit': 'unit', 'units': 'unit', 'mmol': 'mmol', '%': 'percent'}
COUNT = {'tablet', 'capsule', 'dose', 'actuation', 'sachet', 'suppository', 'patch', 'drop', 'vial',
         'ampoule', 'application', 'lozenge'}

NUMERATOR_UNITS = set(MASS) | set(OWN)
DENOMINATOR_UNITS = set(VOLUME) | set(MASS) | COUNT


def canon(unit):
    return (unit or '').strip().replace('μ', 'µ').casefold()


def dimension(unit):
    u = canon(unit)
    if u in MASS:
        return 'mass'
    if u in VOLUME:
        return 'volume'
    if u in OWN:
        return OWN[u]
    if u in COUNT:
        return 'count:' + u
    return None


def to_base(value, unit):
    """(Decimal in the base unit of its dimension, dimension) or (None, None)."""
    u = canon(unit)
    if value is None:
        return None, None
    if u in MASS:
        return value * MASS[u], 'mass'
    if u in VOLUME:
        return value * VOLUME[u], 'volume'
    if u in OWN:
        return value, OWN[u]
    if u in COUNT:
        return value, 'count:' + u
    return None, None


def parse_decimal(text):
    """Strict: digits with an optional single '.' — no commas, no exponents."""
    if isinstance(text, (int,)) and not isinstance(text, bool):
        return Decimal(text)
    if not isinstance(text, str):
        raise ValueError(gettext('a number must be given as text, e.g. "2.5"'))
    t = text.strip()
    if not t or not all(c.isdigit() or c == '.' for c in t) or t.count('.') > 1 or t.startswith('.') \
            or t.endswith('.'):
        raise ValueError(gettext('"{text}" is not a plain number (use digits and one dot)').format(text=text))
    try:
        value = Decimal(t)
    except InvalidOperation:
        raise ValueError(gettext('"{text}" is not a number').format(text=text))
    if value <= 0:
        raise ValueError(gettext('a strength must be greater than zero'))
    return value


def strength_kind(line):
    """'per_unit' (per tablet/dose or no denominator), 'concentration'
    (per volume or per mass of the product), or None when not documented."""
    if line.numerator_value is None or dimension(line.numerator_unit) is None:
        return None
    if not line.denominator_unit:
        return 'per_unit'
    dim = dimension(line.denominator_unit)
    if dim is None:
        return None
    return 'per_unit' if dim.startswith('count:') else 'concentration'


def normalised_strength(line):
    """(kind, numerator dimension, denominator dimension, Decimal ratio) or None."""
    kind = strength_kind(line)
    if kind is None:
        return None
    num, num_dim = to_base(line.numerator_value, line.numerator_unit)
    if not line.denominator_unit:
        return kind, num_dim, 'count:unit', num
    den_value = line.denominator_value if line.denominator_value is not None else Decimal('1')
    den, den_dim = to_base(den_value, line.denominator_unit)
    if not den:
        return None
    if den_dim.startswith('count:'):
        den_dim = 'count:unit'   # 1 tablet = 1 capsule = 1 dose as "one unit of the product"
    return kind, num_dim, den_dim, num / den
