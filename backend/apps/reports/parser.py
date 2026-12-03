"""Turn OCR output of a lab report into draft result rows.

Rules that keep this safe:

* Text is copied as printed: names, values, units and reference ranges are
  never corrected, translated, completed or looked up.
* Only the laboratory's own reference range from the same row is used. There
  are no built-in "normal values" anywhere in MY HEALTH.
* When a table header is found, cells are assigned to columns by position,
  so a value the OCR missed stays empty instead of being taken from the next
  column.
* Rows read with low confidence are not used to fill fields.
* A number that can be read two ways ("1,234" or "1.234": one thousand two
  hundred thirty-four, or one point two three four) is NOT given a numeric
  value unless the user has explicitly set the report's number format.
* Without a table header, columns are guessed from the text order: a range
  is never taken as the result, laboratory marks (H, L, *) are not taken as
  units, and every such row says that its columns were guessed.
* Every read line that did not become a row (except patient/date/lab lines
  and the table header) is returned in ``skipped`` so the user can see it —
  possible results are never discarded silently.
* Every row is a draft that the user must check.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from django.utils.translation import gettext, gettext_lazy

LOW_CONFIDENCE = 0.6
AMBIGUOUS_VALUE = (gettext_lazy('This number can be read in two ways (a thousands separator or a decimal mark). '
                   "Choose the report's number format, or rewrite the number so it can be read only "
                   'one way.'))
AMBIGUOUS_RANGE = (gettext_lazy('A number in this range can be read in two ways (a thousands separator or a decimal '
                   "mark). Choose the report's number format, or rewrite the range."))
# Explicit number formats a user can choose for a report.
FORMAT_DOT = 'dot'        # 1,234.5  — "." decimal mark, "," thousands
FORMAT_COMMA = 'comma'    # 1.234,5  — "," decimal mark, "." or space thousands

HEADER_WORDS = {
    'name': r'test|analyte|parameter|investigation|examination|name|показател\w*|исследован\w*|анализ|наименован\w*|тест',
    'value': r'result\w*|value|результат\w*|значени\w*',
    'unit': r'units?|unit of measure|ед\.?(?:\s*изм\.?)?|единиц\w*',
    'range': r'reference(?:\s+(?:range|interval|values?))?|ref\.?\s*range|range|norm\w*|референс\w*|норм\w*|диапазон\w*',
}
HEADER_RE = {role: re.compile(rf'^\s*(?:{pattern})\s*[:.]?\s*$', re.IGNORECASE) for role, pattern in HEADER_WORDS.items()}
META_RE = re.compile(
    r'^\s*(?:patient|name of patient|пациент|ф\.?\s*и\.?\s*о|date|дата|collected|sampled|received|reported|'
    r'doctor|врач|lab(?:oratory)?|лаборатори\w*|page|стр\w*|sample|образец|order|заказ|age|возраст|sex|пол)\b',
    re.IGNORECASE)
DATE_RE = re.compile(r'(?:collected|sampled|collection date|дата\s+(?:взятия|забора)|взят\w*)\s*[:.]?\s*'
                     r'(\d{1,2})[./-](\d{1,2})[./-](\d{4})', re.IGNORECASE)

# A number as printed: optional minus, digits, and . or , separators.
NUMBER = r'-?\d+(?:[.,]\d+)*'
SPACED_THOUSANDS = re.compile(r'^-?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?$')
QUALIFIERS = {'<': '<', '>': '>', '<=': '<=', '>=': '>=', '≤': '<=', '≥': '>='}
VALUE_RE = re.compile(rf'^\s*(<=|>=|<|>|≤|≥)?\s*({NUMBER})\s*$')
QUALITATIVE_RE = re.compile(
    r'^\s*(negative|positive|neg\.?|pos\.?|not detected|detected|absent|present|normal|trace|'
    r'отрицат\w*|положит\w*|не\s+обнаружен\w*|обнаружен\w*|отсутств\w*|\+{1,4}|-)\s*$', re.IGNORECASE)
SCI_RE = re.compile(r'[x×*]\s*10\s*[\^]?\s*\d|e[+-]?\d', re.IGNORECASE)
RANGE_BETWEEN = re.compile(rf'^\s*(?:от\s*)?({NUMBER})\s*(?:-|–|—|\.\.\.?|…|до|to)\s*({NUMBER})\s*$', re.IGNORECASE)
FLAG_TOKENS = {'h', 'l', 'hh', 'll', 'hi', 'lo', 'high', 'low', '*', '**', '!', '↑', '↓', '+', 'н', 'в', '▲', '▼'}
UNIT_WORDS = {
    'g', 'mg', 'µg', 'μg', 'ug', 'mcg', 'ng', 'pg', 'mmol', 'µmol', 'umol', 'nmol', 'pmol', 'mol', 'l', 'dl', 'ml',
    'fl', 'iu', 'u', 'miu', 'mu', '%', 'sec', 's', 'min', 'h', 'mm', 'ratio', 'mm/h', 'cells',
    'г', 'мг', 'мкг', 'нг', 'пг', 'ммоль', 'мкмоль', 'нмоль', 'пмоль', 'л', 'дл', 'мл', 'фл', 'ед', 'ме', 'сек',
    'с', 'мин', 'ч', 'мм', 'кл',
}
QUALITATIVE_PHRASES = ('not detected', 'не обнаружено', 'не обнаружен', 'не выявлено')
RANGE_UPPER = re.compile(rf'^\s*(<=|<|≤|до|up to|below)\s*({NUMBER})\s*$', re.IGNORECASE)
RANGE_LOWER = re.compile(rf'^\s*(>=|>|≥|от|above|over)\s*({NUMBER})\s*$', re.IGNORECASE)
DECIMAL_COMMA = re.compile(r'(?<![\d.,])\d+,\d{1,2}(?![\d.,])')
DECIMAL_DOT = re.compile(r'(?<![\d.,])\d+\.\d{1,2}(?![\d.,])')
LETTERS = re.compile(r'[A-Za-zА-Яа-яЁё]')


@dataclass
class ParsedRange:
    text: str = ''
    low: Decimal = None
    high: Decimal = None
    low_inclusive: bool = True
    high_inclusive: bool = True
    ambiguous: bool = False

    @property
    def known(self):
        return self.low is not None or self.high is not None


@dataclass
class ParsedValue:
    text: str = ''
    number: Decimal = None
    qualifier: str = ''          # '', '<', '>', '<=', '>='
    qualitative: bool = False
    ambiguous: bool = False      # e.g. "1,234" — thousands or decimal?


@dataclass
class ParsedResult:
    name: str = ''
    value: ParsedValue = field(default_factory=ParsedValue)
    unit: str = ''
    range: ParsedRange = field(default_factory=ParsedRange)
    source_text: str = ''
    confidence: float = 1.0
    issues: list = field(default_factory=list)


@dataclass
class ParsedReport:
    results: list = field(default_factory=list)
    skipped: list = field(default_factory=list)   # read lines with numbers that did not become rows
    collected_on: str = ''       # YYYY-MM-DD only from an explicit "Collected: dd.mm.yyyy"
    warnings: list = field(default_factory=list)


def _grouped(whole, sep):
    """Digits with thousands separators: 1,234,567 / 1.234 / 12 345."""
    parts = whole.lstrip('-').split(sep)
    return len(parts) > 1 and 1 <= len(parts[0]) <= 3 and parts[0] != '0' \
        and all(len(p) == 3 and p.isdigit() for p in parts[1:])


def read_number(text, fmt=''):
    """(Decimal or None, ambiguous).

    Never guesses between a decimal mark and a thousands separator. Without an
    explicit report format (``fmt`` '' ), a single "." or "," followed by
    exactly three digits after a non-zero integer part ("1.234", "1,234"),
    any number with several separators and space-grouped thousands are
    ambiguous: no value. Numbers that can only be decimals ("6,4", "6.4",
    "0.123", "12,25", "1.0250") are read as decimals in any case.
    With ``fmt`` 'dot' or 'comma' the user has said which mark is decimal.
    """
    raw = (text or '').strip().replace('−', '-').replace('\u00a0', ' ').replace('\u202f', ' ')
    sign = '-' if raw.startswith('-') else ''
    body = raw.lstrip('-')
    if not body or not re.fullmatch(r'\d[\d., ]*', body) or not body[-1].isdigit():
        return None, False
    if ' ' in body:
        whole, _, frac = body.partition(',' if fmt == FORMAT_COMMA else '.')
        if not fmt or not _grouped(whole, ' ') or (frac and not frac.isdigit()):
            return None, bool(re.fullmatch(r'\d{1,3}( \d{3})+([.,]\d+)?', body))
        return Decimal(sign + whole.replace(' ', '') + ('.' + frac if frac else '')), False
    seps = re.findall(r'[.,]', body)
    if not seps:
        return Decimal(sign + body), False
    if len(seps) == 1:
        whole, frac = re.split(r'[.,]', body)
        sep = seps[0]
        could_be_thousands = len(frac) == 3 and whole != '0' and len(whole) <= 3
        if not could_be_thousands:
            return Decimal(f'{sign}{whole}.{frac}'), False
        if not fmt:
            return None, True
        decimal_mark = '.' if fmt == FORMAT_DOT else ','
        return (Decimal(f'{sign}{whole}.{frac}') if sep == decimal_mark
                else Decimal(f'{sign}{whole}{frac}')), False
    # Several separators: only meaningful with an explicit format.
    if not fmt:
        return None, True
    decimal_mark, thousands = ('.', ',') if fmt == FORMAT_DOT else (',', '.')
    whole, _, frac = body.partition(decimal_mark)
    if decimal_mark in frac or (frac and not frac.isdigit()) or not _grouped(whole, thousands):
        return None, True
    return Decimal(sign + whole.replace(thousands, '') + ('.' + frac if frac else '')), False


def _decimal(text, fmt=''):
    return read_number(text, fmt)[0]


def parse_value(text, fmt=''):
    text = (text or '').strip()
    value = ParsedValue(text=text)
    if not text:
        return value
    if QUALITATIVE_RE.match(text):
        value.qualitative = True
        return value
    if SPACED_THOUSANDS.match(text):
        value.number, value.ambiguous = read_number(text, fmt)
        return value
    match = VALUE_RE.match(text)
    if match and not SCI_RE.search(text):
        value.qualifier = QUALIFIERS.get(match.group(1) or '', '')
        value.number, value.ambiguous = read_number(match.group(2), fmt)
    return value


def parse_range(text, fmt=''):
    text = (text or '').strip()
    rng = ParsedRange(text=text)
    if not text:
        return rng
    if match := RANGE_BETWEEN.match(text):
        (low, amb_low), (high, amb_high) = read_number(match.group(1), fmt), read_number(match.group(2), fmt)
        rng.ambiguous = amb_low or amb_high
        if low is not None and high is not None and low <= high and not rng.ambiguous:
            rng.low, rng.high = low, high
        return rng
    if match := RANGE_UPPER.match(text):
        rng.high, rng.ambiguous = read_number(match.group(2), fmt)
        rng.high_inclusive = match.group(1) not in ('<', 'below')
        return rng
    if match := RANGE_LOWER.match(text):
        rng.low, rng.ambiguous = read_number(match.group(2), fmt)
        rng.low_inclusive = match.group(1) not in ('>', 'above', 'over')
        return rng
    return rng  # unrecognised text (e.g. "negative", or with units) stays as text only


def compare(value, rng):
    """'above' | 'below' | 'within' | 'unknown' | 'not_numeric'.

    Uses only the laboratory's range. A value written with < or > is an
    interval; it is classified only when the whole interval is on one side.
    """
    if value.ambiguous or rng.ambiguous:
        return 'unknown'      # never compare a number that can be read two ways
    if value.qualitative or (value.number is None and value.text):
        return 'not_numeric'
    if value.number is None or not rng.known:
        return 'unknown'
    v, q = value.number, value.qualifier
    # value interval [lo, hi] with open/closed ends
    lo, lo_open = (None, True) if q in ('<', '<=') else (v, q == '>')
    hi, hi_open = (None, True) if q in ('>', '>=') else (v, q == '<')

    def below_low():   # whole value interval is under the range
        if rng.low is None or hi is None:
            return False
        return hi < rng.low or (hi == rng.low and (hi_open or not rng.low_inclusive))

    def above_high():
        if rng.high is None or lo is None:
            return False
        return lo > rng.high or (lo == rng.high and (lo_open or not rng.high_inclusive))

    def inside():
        low_ok = rng.low is None or (lo is not None and (lo > rng.low or (lo == rng.low and (rng.low_inclusive or lo_open))))
        high_ok = rng.high is None or (hi is not None and (hi < rng.high or (hi == rng.high and (rng.high_inclusive or hi_open))))
        return low_ok and high_ok

    if below_low():
        return 'below'
    if above_high():
        return 'above'
    if inside():
        return 'within'
    return 'unknown'


# ------------------------------------------------------------------ rows

def _rows_from_boxes(lines):
    """Group positioned lines into table rows (per page, by vertical centre)."""
    rows = []
    for page in sorted({line.page for line in lines}):
        items = sorted((l for l in lines if l.page == page), key=lambda l: l.y + l.h / 2)
        heights = sorted(l.h for l in items) or [0.02]
        tolerance = max(heights[len(heights) // 2] * 0.6, 0.004)
        current, centre = [], None
        for line in items:
            mid = line.y + line.h / 2
            if current and abs(mid - centre) > tolerance:
                rows.append(sorted(current, key=lambda l: l.x))
                current = []
            current.append(line)
            centre = sum(l.y + l.h / 2 for l in current) / len(current)
        if current:
            rows.append(sorted(current, key=lambda l: l.x))
    return rows


def _split_cells(text):
    parts = [p.strip() for p in re.split(r'\t+| {2,}', text) if p.strip()]
    return parts or [text.strip()]


def _header_columns(cells):
    """{role: x} if at least two cells are table headings."""
    found = {}
    for cell in cells:
        for role, regex in HEADER_RE.items():
            if role not in found and regex.match(cell['text']):
                found[role] = cell['x']
                break
    return found if len(found) >= 2 and 'value' in found else None


def _assign_by_columns(cells, columns):
    ordered = sorted(columns.items(), key=lambda kv: kv[1])
    out = {role: [] for role in columns}
    for cell in cells:
        role = ordered[0][0]
        for name, x in ordered:
            if cell['x'] is not None and cell['x'] >= x - 0.02:
                role = name
        out[role].append(cell['text'])
    return {role: ' '.join(parts).strip() for role, parts in out.items()}


def _merge_tokens(words):
    """Join tokens that belong together: "< 5", "15 - 150", "от 120 до 160",
    "not detected"."""
    out, i = [], 0
    while i < len(words):
        w = words[i]
        nxt = words[i + 1] if i + 1 < len(words) else None
        third = words[i + 2] if i + 2 < len(words) else None
        low = w.casefold()
        phrase = next((p for p in QUALITATIVE_PHRASES if ' '.join(x.casefold() for x in words[i:i + len(p.split())]) == p), None)
        if phrase:
            n = len(phrase.split())
            out.append(' '.join(words[i:i + n]))
            i += n
            continue
        if low == 'от' and third is not None and third.casefold() == 'до' and i + 3 < len(words):
            out.append(' '.join(words[i:i + 4]))
            i += 4
            continue
        if w in ('<', '>', '<=', '>=', '≤', '≥') or low in ('до', 'от', 'up', 'below', 'above', 'over'):
            if nxt is not None and re.fullmatch(NUMBER, nxt.replace('−', '-')):
                out.append(f'{w} {nxt}')
                i += 2
                continue
        if nxt in ('-', '–', '—', '...', '..', '…', 'to') and third is not None \
                and re.fullmatch(NUMBER, w.replace('−', '-')) and re.fullmatch(NUMBER, third.replace('−', '-')):
            out.append(f'{w} {nxt} {third}')
            i += 3
            continue
        out.append(w)
        i += 1
    return out


UNREADABLE = re.compile(r'^[^\wА-Яа-яЁё<>≤≥%/+-]+$|^\?+$')
SIGN_VALUES = {'+', '++', '+++', '++++', '-'}


def _kind(token):
    low = token.casefold()
    if low in FLAG_TOKENS:
        return 'flag'
    if UNREADABLE.match(token):
        return 'unreadable'
    value, rng = parse_value(token), parse_range(token)
    is_value = value.number is not None or value.qualitative or value.ambiguous
    is_range = rng.known or rng.ambiguous
    qualified = bool(re.match(r'^\s*(<=|>=|<|>|≤|≥)', token))
    if is_range and (not is_value or not qualified):
        return 'range'
    if is_value and is_range:
        return 'qnum'          # "<5": a result or an upper limit
    if is_value:
        return 'value'
    if '/' in token or '%' in token or '^' in token or low in UNIT_WORDS or re.match(r'^[x×]10', low):
        return 'unit'
    return 'text'


def _assign_by_type(texts):
    """No header: name = leading words, then result, unit and range by their
    shape. A range is never used as the result; lab marks are not units."""
    words = []
    for text in texts:
        words.extend(text.split())
    tokens = _merge_tokens(words)
    out = {'name': '', 'value': '', 'unit': '', 'range': '', 'issues': []}
    kinds = [_kind(t) for t in tokens]
    k = 0
    name = []
    while k < len(tokens) and (kinds[k] == 'text' or (kinds[k] == 'unit' and k == 0)):
        name.append(tokens[k])
        k += 1
    out['name'] = ' '.join(name)
    unit, extra, flags, unreadable = [], [], [], []
    for token, kind in zip(tokens[k:], kinds[k:]):
        if kind == 'unreadable':
            unreadable.append(token)
        elif kind == 'flag':
            flags.append(token)
        elif kind in ('value', 'qnum') and not out['value'] and not out['range']:
            out['value'] = token
        elif kind in ('range', 'qnum') and not out['range']:
            out['range'] = token
        elif kind == 'unit' and not unit:
            unit.append(token)
        else:
            extra.append(token)
    out['unit'] = ' '.join(unit)
    if not out['value'] and len(flags) == 1 and flags[0] in SIGN_VALUES and not out['range']:
        out['value'] = flags.pop()          # "Protein +": a qualitative result, not a lab mark
    if unreadable:
        out['unreadable'] = True        # language-independent marker (messages are translated)
        out['issues'].append(gettext('Part of this line could not be read (“{value}”) — enter the result from the document.').format(value=" ".join(unreadable)[:20]))
    if flags:
        out['issues'].append(gettext("A laboratory mark ({join}) was ignored — MY HEALTH compares the result with the laboratory's range itself.").format(join=" ".join(flags)))
    if extra:
        out['issues'].append(gettext('Some text on this line was not used ({value}) — check the row.').format(value=" ".join(extra)[:60]))
    if out['range'] and not out['value']:
        out['issues'].append(gettext('Only a range was found on this line; the result was left empty.'))
    return out


def parse_lines(lines):
    """``lines``: OCRLine objects (with or without boxes). Returns ParsedReport."""
    report = ParsedReport()
    for line in lines:
        date = DATE_RE.search(line.text)
        if date and not report.collected_on:
            day, month, year = (int(x) for x in date.groups())
            if 1 <= day <= 31 and 1 <= month <= 12:
                report.collected_on = f'{year:04d}-{month:02d}-{day:02d}'

    if lines and all(getattr(l, 'has_box', False) for l in lines):
        raw_rows = [[{'text': l.text, 'x': l.x, 'conf': l.confidence} for l in row]
                    for row in _rows_from_boxes(lines)]
    else:
        raw_rows = [[{'text': t, 'x': None, 'conf': l.confidence} for t in _split_cells(l.text)]
                    for l in lines]

    columns = None
    for row in raw_rows:
        texts = [c['text'] for c in row]
        joined = '  '.join(texts)
        header = _header_columns(row) if row[0]['x'] is not None else None
        if header:
            columns = header
            continue
        if META_RE.match(texts[0]):
            continue          # patient / date / lab lines: not results, never listed
        if not LETTERS.search(texts[0]):
            report.skipped.append(joined[:200])
            continue
        if columns:
            fields = _assign_by_columns(row, columns)
            fields.setdefault('name', '')
            fields['issues'] = []
        else:
            fields = _assign_by_type(texts)
            fields['issues'].insert(0, gettext('No table header was found, so the columns were guessed from the '
                                       'order of the text — check every field.'))
        if not fields.get('name') or not LETTERS.search(fields['name']):
            report.skipped.append(joined[:200])
            continue
        if not (fields.get('value') or fields.get('range') or fields.get('unit')) \
                and not fields.get('unreadable'):
            # A heading, a comment — or a result we cannot split safely ("Urine color Yellow").
            # Never dropped silently: listed for the user.
            report.skipped.append(joined[:200])
            continue

        confidence = min(c['conf'] for c in row)
        result = ParsedResult(source_text=joined[:500], confidence=confidence)
        if confidence < LOW_CONFIDENCE:
            result.issues.append(gettext('This row was hard to read. Enter it yourself from the document.'))
            report.results.append(result)
            continue
        if fields.get('value') and UNREADABLE.match(fields['value']):
            fields.setdefault('issues', []).append(gettext('The result could not be read (“{value}”) — enter it from the document.').format(value=fields["value"][:20]))
            fields['value'] = ''
        result.name = fields['name'][:160]
        result.value = parse_value(fields.get('value', ''))
        result.unit = fields.get('unit', '')[:40]
        result.range = parse_range(fields.get('range', ''))
        result.issues.extend(fields.get('issues', []))
        if not result.value.text:
            result.issues.append(gettext('The result could not be read — enter it from the document.'))
        elif result.value.ambiguous:
            result.issues.append(AMBIGUOUS_VALUE)
        elif result.value.number is None and not result.value.qualitative:
            result.issues.append(gettext('The result is not a plain number — check it against the document.'))
        if result.unit and re.search(r'\d', result.unit) and not re.search(r'10\s*[\^*]|10[⁰-⁹]', result.unit):
            result.issues.append(gettext('The unit contains digits — check it against the document.'))
        if not result.range.text:
            result.issues.append(gettext('No reference range was printed for this row.'))
        elif result.range.ambiguous:
            result.issues.append(AMBIGUOUS_RANGE)
        elif not result.range.known:
            result.issues.append(gettext('The reference range is not a simple number range — shown as printed.'))
        report.results.append(result)

    if not report.results:
        report.warnings.append(gettext('No results could be reliably recognised. Please enter them yourself '
                               'while looking at the document.'))
    return report


def format_hint(text):
    """A HINT for the review page only — never applied automatically: which
    decimal mark the document's unambiguous numbers use ('dot', 'comma' or '')."""
    commas, dots = len(DECIMAL_COMMA.findall(text or '')), len(DECIMAL_DOT.findall(text or ''))
    if commas and not dots:
        return FORMAT_COMMA
    if dots and not commas:
        return FORMAT_DOT
    return ''
