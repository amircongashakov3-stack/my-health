"""Turn recognised prescription text into a *draft* list of medicines.

Rules that keep this honest:

* Text is copied as it was read. Names and doses are never corrected,
  completed, translated or looked up.
* A line read with low confidence is not used to fill fields; the user
  sees the raw text and types the value themselves.
* Every item is marked for review. If no medicine line can be found, the
  result is empty and the user is asked to enter the prescription.
"""

import re
from dataclasses import dataclass, field
from django.utils.translation import gettext

LOW_CONFIDENCE = 0.6

UNIT = r'(?:mg|mcg|µg|μg|g|ml|mL|IU|ME|units?|%|мг|мкг|г|мл|ЕД|МЕ)'
STRENGTH_RE = re.compile(
    rf'(?<![\w.])(\d+(?:[.,]\d+)?\s?{UNIT}(?:\s?/\s?\d*(?:[.,]\d+)?\s?{UNIT})?)(?![\w])',
    re.IGNORECASE,
)

FORM_WORDS = {
    'tablet': r'tablets?|tabs?\b|tab\.|табл\w*|таб\.',
    'capsule': r'capsules?|caps?\b|caps\.|капс\w*',
    'syrup': r'syrup|сироп\w*',
    'suspension': r'suspension|susp\.|суспенз\w*',
    'injection': r'injections?|inj\.|ampoules?|amp\.|ампул\w*|инъекц\w*',
    'solution': r'solution|sol\.|раствор\w*|р-р',
    'drops': r'drops|gtt\.?|капл\w*',
    'ointment': r'ointment|ung\.|мазь|мази',
    'cream': r'cream|крем\w*',
    'gel': r'\bgel\b|гель',
    'spray': r'spray|спрей',
    'inhaler': r'inhaler|ингалят\w*|аэрозол\w*',
    'powder': r'powder|порош\w*',
    'suppository': r'suppositor\w*|supp\.|свеч\w*',
    'patch': r'\bpatch\w*|пластыр\w*',
}
FORM_RE = {form: re.compile(rf'(?:{pattern})', re.IGNORECASE) for form, pattern in FORM_WORDS.items()}

PRESCRIPTION_MARK = re.compile(r'^\s*(?:rp|rx|recipe)\s*[.:]*\s*', re.IGNORECASE)
NUMBERING = re.compile(r'^\s*\d{1,2}\s*[.)]\s+')
INSTRUCTION_START = re.compile(r'^\s*(?:s\s*[.:]|sig\s*[.:]?|д\s*\.?\s*с\s*[.:]|с\s*[.:]|по\s+\d|'
                               r'take\s|принимать|применять|apply\s|use\s)', re.IGNORECASE)
# "1 tablet twice a day", "2 капсулы ..." — a count followed by a form word.
COUNT_THEN_FORM = re.compile(r'^\s*(?:\d+(?:[.,]\d+)?|½|one|two|half)\s+(?:' +
                             '|'.join(FORM_WORDS.values()) + r')', re.IGNORECASE)
# Header lines that are never a medicine, even if they contain a number + unit.
HEADER_LABEL = re.compile(
    r'^\s*(?:date|дата|doctor|physician|врач|patient|пациент|ф\.?\s*и\.?\s*о|name|имя|'
    r'address|адрес|age|возраст|weight|вес|total|итого|clinic|клиника|hospital|больница|'
    r'tel|phone|тел|policy|полис|diagnos\w*|диагноз)\b', re.IGNORECASE)
# A 4-digit year followed by "г." / "g." is a date, not a dose.
YEAR_UNIT = re.compile(r'(?:19|20)\d{2}\s?(?:г|g)\b\.?', re.IGNORECASE)
INSTRUCTION_MARK = re.compile(r'^\s*(?:s\s*[.:]|sig\s*[.:]?|д\s*\.?\s*с\s*[.:]|с\s*[.:])\s*', re.IGNORECASE)
DOCTOR_RE = re.compile(r'(?<![\w])(?:doctor|dr\b\.?|physician|врач)\s*[:.]?\s*(.+)', re.IGNORECASE)
DATE_RE = re.compile(r'(?:date|дата)\s*[:.]?\s*(\d{1,2})[./-](\d{1,2})[./-](\d{4})', re.IGNORECASE)
NAME_RE = re.compile(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-' ]{2,}")


@dataclass
class ParsedItem:
    medicine_name: str = ''
    strength: str = ''
    form: str = ''
    instructions: str = ''
    source_text: str = ''
    confidence: float = 0.0
    issues: list = field(default_factory=list)


@dataclass
class ParsedPrescription:
    items: list = field(default_factory=list)
    doctor_name: str = ''
    issued_on: str = ''   # YYYY-MM-DD, only from an explicit "Date: dd.mm.yyyy"
    warnings: list = field(default_factory=list)


def detect_form(text):
    for form, pattern in FORM_RE.items():
        if pattern.search(text):
            return form
    return ''


def _first_form_match(text):
    best = None
    for pattern in FORM_RE.values():
        match = pattern.search(text)
        if match and (best is None or match.start() < best.start()):
            best = match
    return best


def _is_instruction(text):
    return bool(INSTRUCTION_START.match(text) or COUNT_THEN_FORM.match(text))


def _is_medicine_line(text):
    if PRESCRIPTION_MARK.match(text):
        return True
    if HEADER_LABEL.match(text) or _is_instruction(text):
        return False
    without_years = YEAR_UNIT.sub(' ', text)
    return bool(STRENGTH_RE.search(without_years) or _first_form_match(without_years))


def _extract_name(text):
    """The words before the first strength or form word, exactly as read."""
    body = PRESCRIPTION_MARK.sub('', text)
    body = NUMBERING.sub('', body)
    cut = len(body)
    strength = STRENGTH_RE.search(body)
    if strength:
        cut = min(cut, strength.start())
    form = _first_form_match(body)
    if form:
        cut = min(cut, form.start())
    candidate = body[:cut].strip(' .,:;-—')
    if not candidate and form is not None and form.start() == 0:
        # Latin style "Tab. Paracetamol 500 mg": the name follows the form word.
        rest = body[form.end():]
        stop = STRENGTH_RE.search(rest)
        candidate = (rest[:stop.start()] if stop else rest).strip(' .,:;-—')
    match = NAME_RE.search(candidate)
    if not match:
        return ''
    name = match.group(0).strip(' -')
    letters = sum(ch.isalpha() for ch in name)
    return name if letters >= 3 else ''


def parse_lines(lines):
    """``lines`` is a list of (text, confidence). Returns ParsedPrescription."""
    result = ParsedPrescription()
    current = None

    for text, confidence in lines:
        text = (text or '').strip()
        if not text:
            continue

        if not result.doctor_name:
            doctor = DOCTOR_RE.search(text)
            if doctor and confidence >= LOW_CONFIDENCE and not _is_medicine_line(text):
                result.doctor_name = doctor.group(1).split('  ')[0].strip()[:120]
        if not result.issued_on:
            date = DATE_RE.search(text)
            if date and confidence >= LOW_CONFIDENCE:
                day, month, year = (int(x) for x in date.groups())
                if 1 <= day <= 31 and 1 <= month <= 12:
                    result.issued_on = f'{year:04d}-{month:02d}-{day:02d}'

        if current is not None and _is_instruction(text) and not current.instructions:
            current.source_text = f'{current.source_text}\n{text}'[:500]
            if confidence >= LOW_CONFIDENCE:
                current.instructions = INSTRUCTION_MARK.sub('', text).strip()[:300]
            else:
                current.issues.append(gettext('Instructions were hard to read — copy them from the document.'))
            current.confidence = min(current.confidence, confidence)
            continue

        if not _is_medicine_line(text):
            continue

        item = ParsedItem(source_text=text[:500], confidence=confidence)
        if confidence < LOW_CONFIDENCE:
            item.issues.append(gettext('This line was hard to read. Enter the medicine yourself from the document.'))
        else:
            item.medicine_name = _extract_name(text)
            strength = STRENGTH_RE.search(text)
            item.strength = strength.group(1).strip() if strength else ''
            item.form = detect_form(PRESCRIPTION_MARK.sub('', text))
            if not item.medicine_name:
                item.issues.append(gettext('The medicine name could not be read — enter it from the document.'))
            if not item.strength:
                item.issues.append(gettext('No strength found on this line — check the document.'))
        result.items.append(item)
        current = item

    if not result.items:
        result.warnings.append(gettext('No medicines could be reliably recognised. Please enter them '
                               'yourself while looking at the document.'))
    return result
