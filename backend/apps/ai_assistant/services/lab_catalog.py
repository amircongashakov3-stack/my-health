"""Closed catalog of reviewed, general descriptions of common laboratory tests.

This is the ONLY source of medical wording shown in lab explanations. The AI
may only choose an entry id for a result; it never writes text that is shown.
Each description says what a test measures in general terms — no diagnoses,
no causes, no treatment, no normal values. The position sentence ("above the
range printed by your laboratory") is a fixed server template driven by the
flag MY HEALTH computed from the laboratory's own range.

An entry is used for a result only if the result's unit is one of the
entry's units (unit keys: lower-case, no spaces). Different units are never
treated as the same test.
"""

import re
from dataclasses import dataclass

CATALOG_VERSION = '2026-11-28.1'

def alias_key(text):
    """Comparison key for test names: lower-case letters and digits only."""
    return re.sub(r'[^0-9a-zа-яё]+', '', (text or '').casefold().replace('ё', 'е'))


def unit_variants(*units):
    out = set()
    for unit in units:
        key = re.sub(r'\s+', '', unit.casefold())
        out.add(key)
        if 'µ' in key:
            out.update({key.replace('µ', 'u'), key.replace('µ', 'μ'), key.replace('µ', 'mc')})
    return frozenset(out)


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    description: str
    aliases: tuple
    units: frozenset


def _e(id, name, description, aliases, units):
    return Entry(id, name, description, tuple(alias_key(a) for a in aliases), unit_variants(*units))


_COUNT_9 = ('10^9/l', 'x10^9/l', '×10^9/l', '10*9/l', '10⁹/l', '×10⁹/l', 'x10⁹/l', '10^3/µl',
            '10^3/ul', 'x10^3/µl', 'x10^3/ul', 'k/µl', 'k/ul', 'тыс/мкл', '10^9/л', '×10^9/л', '10⁹/л',
            '×10⁹/л')
_COUNT_12 = ('10^12/l', 'x10^12/l', '×10^12/l', '10*12/l', '10¹²/l', '×10¹²/l', 't/l', '10^6/µl',
             '10^6/ul', 'x10^6/µl', 'x10^6/ul', 'm/µl', 'm/ul', 'млн/мкл', '10^12/л', '×10^12/л',
             '10¹²/л', '×10¹²/л')
_MMOL = ('mmol/l', 'ммоль/л')
_MGDL = ('mg/dl', 'мг/дл')
_UMOL = ('µmol/l', 'мкмоль/л')
_UL = ('u/l', 'iu/l', 'ед/л', 'ме/л')

ENTRIES = (
    _e('glucose', 'Glucose',
       'The amount of glucose, a sugar the body uses for energy, in the sample.',
       ('glucose', 'blood glucose', 'fasting glucose', 'glu', 'glucose fasting', 'глюкоза',
        'глюкоза крови', 'глюкоза натощак'), _MMOL + _MGDL),
    _e('hba1c', 'HbA1c (glycated hemoglobin)',
       'The share of hemoglobin that has glucose attached. It reflects the average blood glucose '
       'level over roughly the previous few months.',
       ('hba1c', 'hb a1c', 'a1c', 'glycated hemoglobin', 'glycated haemoglobin', 'glycosylated hemoglobin',
        'гликированный гемоглобин', 'гликозилированный гемоглобин'), ('%', 'mmol/mol', 'ммоль/моль')),
    _e('hemoglobin', 'Hemoglobin',
       'The protein in red blood cells that carries oxygen around the body.',
       ('hemoglobin', 'haemoglobin', 'hgb', 'hb', 'гемоглобин'), ('g/l', 'g/dl', 'г/л', 'г/дл')),
    _e('rbc', 'Red blood cells',
       'The number of red blood cells in a given volume of blood.',
       ('rbc', 'red blood cells', 'red blood cell count', 'erythrocytes', 'эритроциты'), _COUNT_12),
    _e('wbc', 'White blood cells',
       'The number of white blood cells, which are part of the immune system, in a given volume of blood.',
       ('wbc', 'white blood cells', 'white blood cell count', 'leukocytes', 'leucocytes', 'лейкоциты'), _COUNT_9),
    _e('platelets', 'Platelets',
       'The number of platelets, small blood cells that help blood to clot, in a given volume of blood.',
       ('plt', 'platelets', 'platelet count', 'thrombocytes', 'тромбоциты'), _COUNT_9),
    _e('hematocrit', 'Hematocrit',
       'The share of the blood volume that is made up of red blood cells.',
       ('hct', 'hematocrit', 'haematocrit', 'гематокрит'), ('%', 'l/l', 'л/л')),
    _e('mcv', 'Mean cell volume (MCV)',
       'The average size of the red blood cells.',
       ('mcv', 'mean cell volume', 'mean corpuscular volume', 'средний объем эритроцита'), ('fl', 'фл')),
    _e('esr', 'Erythrocyte sedimentation rate (ESR)',
       'How quickly red blood cells settle to the bottom of a test tube over a set time.',
       ('esr', 'erythrocyte sedimentation rate', 'соэ', 'скорость оседания эритроцитов'),
       ('mm/h', 'mm/hr', 'мм/ч', 'мм/час')),
    _e('crp', 'C-reactive protein (CRP)',
       'A protein made by the liver. Its level in the blood can change in response to inflammation '
       'in the body.',
       ('crp', 'c reactive protein', 'c-reactive protein', 'hs-crp', 'срб', 'с реактивный белок',
        'c-реактивный белок', 'с-реактивный белок'), ('mg/l', 'мг/л', 'mg/dl', 'мг/дл')),
    _e('cholesterol', 'Total cholesterol',
       'The total amount of cholesterol, a fatty substance the body needs, in the blood.',
       ('cholesterol', 'total cholesterol', 'cholesterol total', 'chol', 'холестерин', 'холестерин общий',
        'общий холестерин'), _MMOL + _MGDL),
    _e('ldl', 'LDL cholesterol',
       'Cholesterol carried in the blood by low-density lipoproteins.',
       ('ldl', 'ldl cholesterol', 'ldl-c', 'cholesterol ldl', 'лпнп', 'холестерин лпнп', 'хс лпнп'),
       _MMOL + _MGDL),
    _e('hdl', 'HDL cholesterol',
       'Cholesterol carried in the blood by high-density lipoproteins.',
       ('hdl', 'hdl cholesterol', 'hdl-c', 'cholesterol hdl', 'лпвп', 'холестерин лпвп', 'хс лпвп'),
       _MMOL + _MGDL),
    _e('triglycerides', 'Triglycerides',
       'The amount of triglycerides, a type of fat, in the blood.',
       ('triglycerides', 'tg', 'trig', 'триглицериды'), _MMOL + _MGDL),
    _e('creatinine', 'Creatinine',
       'A waste product made by the muscles that the kidneys remove from the blood.',
       ('creatinine', 'crea', 'creat', 'креатинин'), _UMOL + _MGDL),
    _e('urea', 'Urea',
       'A waste product formed when the body breaks down protein. The kidneys remove it from the blood.',
       ('urea', 'мочевина'), _MMOL),
    _e('uric_acid', 'Uric acid',
       'A waste product formed when the body breaks down substances called purines.',
       ('uric acid', 'urate', 'мочевая кислота'), _UMOL + _MGDL),
    _e('alt', 'ALT (alanine aminotransferase)',
       'An enzyme found mainly in the liver.',
       ('alt', 'alat', 'sgpt', 'alanine aminotransferase', 'алт', 'алат', 'аланинаминотрансфераза'), _UL),
    _e('ast', 'AST (aspartate aminotransferase)',
       'An enzyme found in the liver, the heart and the muscles.',
       ('ast', 'asat', 'sgot', 'aspartate aminotransferase', 'аст', 'асат', 'аспартатаминотрансфераза'), _UL),
    _e('bilirubin', 'Total bilirubin',
       'A yellow substance formed when old red blood cells are broken down. The liver processes it.',
       ('bilirubin', 'total bilirubin', 'bilirubin total', 'tbil', 'билирубин', 'билирубин общий',
        'общий билирубин'), _UMOL + _MGDL),
    _e('total_protein', 'Total protein',
       'The total amount of protein in the liquid part of the blood.',
       ('total protein', 'protein total', 'tp', 'общий белок', 'белок общий'), ('g/l', 'g/dl', 'г/л', 'г/дл')),
    _e('sodium', 'Sodium',
       'The amount of sodium, a mineral that helps balance fluids in the body, in the blood.',
       ('sodium', 'na', 'na+', 'натрий'), _MMOL),
    _e('potassium', 'Potassium',
       'The amount of potassium, a mineral the nerves and muscles need, in the blood.',
       ('potassium', 'k', 'k+', 'калий'), _MMOL),
    _e('tsh', 'TSH (thyroid-stimulating hormone)',
       'A hormone made by the pituitary gland that controls how active the thyroid gland is.',
       ('tsh', 'thyrotropin', 'thyroid stimulating hormone', 'ттг', 'тиреотропный гормон'),
       ('miu/l', 'mu/l', 'µiu/ml', 'uiu/ml', 'мме/л', 'мкме/мл', 'мме/мл', 'мед/л')),
    _e('ft4', 'Free T4 (free thyroxine)',
       'The amount of free thyroxine, a hormone made by the thyroid gland, in the blood.',
       ('free t4', 'ft4', 't4 free', 'free thyroxine', 'т4 свободный', 'свободный т4'),
       ('pmol/l', 'пмоль/л', 'ng/dl', 'нг/дл')),
    _e('ferritin', 'Ferritin',
       'A protein that stores iron. Its level reflects how much iron the body has in store.',
       ('ferritin', 'ферритин'), ('ng/ml', 'µg/l', 'нг/мл', 'мкг/л')),
    _e('iron', 'Serum iron',
       'The amount of iron in the liquid part of the blood.',
       ('iron', 'serum iron', 'fe', 'железо', 'железо сывороточное', 'сывороточное железо'),
       _UMOL + ('µg/dl', 'мкг/дл')),
    _e('vitamin_d', 'Vitamin D (25-hydroxyvitamin D)',
       'The amount of vitamin D in the blood, measured as 25-hydroxyvitamin D.',
       ('vitamin d', '25-oh vitamin d', '25 oh vitamin d', '25(oh)d', 'vitamin d 25-oh', 'витамин d',
        '25-oh витамин d', 'витамин d 25-oh'), ('ng/ml', 'nmol/l', 'нг/мл', 'нмоль/л')),
    _e('vitamin_b12', 'Vitamin B12',
       'The amount of vitamin B12 in the blood.',
       ('vitamin b12', 'b12', 'cobalamin', 'витамин b12', 'кобаламин'), ('pg/ml', 'pmol/l', 'пг/мл', 'пмоль/л')),
)

BY_ID = {entry.id: entry for entry in ENTRIES}
IDS = tuple(BY_ID)

POSITION_TEXT = {
    'above': 'Your result is above the range printed by your laboratory on this report.',
    'below': 'Your result is below the range printed by your laboratory on this report.',
    'within': 'Your result is within the range printed by your laboratory on this report.',
    'unknown': ('MY HEALTH could not compare this result: the laboratory did not print a range '
                'that can be compared, or the value is not a plain number.'),
    'not_numeric': 'This result is written as text, so it is shown as printed and not compared.',
}
DOCTOR_TEXT = 'Discuss what this means for you with your doctor.'


def match_by_name(name):
    """Entry whose alias equals the test name exactly (after normalisation), or None."""
    key = alias_key(name)
    if not key:
        return None
    for entry in ENTRIES:
        if key in entry.aliases:
            return entry
    return None


def unit_fits(entry, unit):
    return re.sub(r'\s+', '', (unit or '').casefold()) in entry.units


def render(entry, flag, *, match):
    """The full text shown for one result — catalog text + fixed templates only."""
    return {
        'catalog_id': entry.id,
        'catalog_name': entry.name,
        'what_it_measures': entry.description,
        'position_text': POSITION_TEXT.get(flag, POSITION_TEXT['unknown']),
        'doctor_text': DOCTOR_TEXT,
        'match': match,
    }


def prompt_listing():
    """Catalog ids and names for the AI prompt (no descriptions needed)."""
    return [{'id': e.id, 'name': e.name} for e in ENTRIES]
