"""CSV exports (UTF-8 with BOM so spreadsheet programs read Cyrillic correctly).

* Only the open profile's records; no names, e-mail or other identifiers.
* Dates: ISO 8601 in the profile's time zone (a ``timezone`` column says which).
* Units exactly as recorded / printed — never converted.
* Formula injection: any TEXT cell that starts with = + - @ TAB or CR is
  prefixed with an apostrophe (OWASP), so spreadsheets treat it as text.
"""

import csv
import io
import re
import unicodedata

LIMITS = {'blood-pressure': 20000, 'intake': 50000, 'labs': 20000, 'sleep': 20000}
DANGEROUS = ('=', '+', '-', '@', '\t', '\r')
# Stage 16: also full-width / alternative forms that spreadsheets may normalise to formula prefixes.
_TRIGGERS = set('=+-@|%') | {'\uff1d', '\uff0b', '\uff0d', '\uff20', '\u2212', '\ufe62', '\ufe63', '\ufe66'}
_NUMBER = re.compile(r'^[+-]?\d+(?:[.,]\d+)?$')


def safe(value):
    """Neutralise spreadsheet formulas in TEXT cells (OWASP CSV injection). Leading whitespace and
    control characters are skipped when looking for a trigger; plain numbers (e.g. "-5.2") stay
    numbers so medical values are not altered."""
    if value is None:
        return ''
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if _NUMBER.match(text.strip()):
        return text
    stripped = text.lstrip(' \t\r\n\x0b\x0c\x00\u00a0\u200b\ufeff')
    if text.startswith(('\t', '\r', '\n')) or (stripped and (stripped[0] in _TRIGGERS or
                                                         unicodedata.normalize('NFKC', stripped[0]) in _TRIGGERS)):
        return "'" + text
    return text


def _write(header, rows):
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator='\r\n')
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return ('﻿' + buffer.getvalue()).encode('utf-8')


def blood_pressure(profile, period):
    from apps.health.models import Measurement
    tz = period.tz
    qs = (Measurement.objects.filter(user=profile, kind__in=[Measurement.Kind.BLOOD_PRESSURE, Measurement.Kind.PULSE],
                                     measured_at__gte=period.start_dt, measured_at__lt=period.end_dt)
          .order_by('measured_at', 'id')[:LIMITS['blood-pressure']])
    rows = []
    for m in qs:
        bp = m.kind == Measurement.Kind.BLOOD_PRESSURE
        rows.append([m.measured_at.astimezone(tz).isoformat(timespec='minutes'), str(tz), m.kind,
                     f'{m.value:.0f}' if bp else '', f'{m.value2:.0f}' if bp and m.value2 is not None else '',
                     '' if bp else f'{m.value:.0f}', m.unit, safe(m.comment), 'entered by user'])
    return _write(['measured_at', 'timezone', 'type', 'systolic', 'diastolic', 'pulse', 'unit', 'comment', 'source'],
                  rows), len(rows)


def intake(profile, period, now=None):
    from django.utils import timezone

    from apps.reminders.models import DoseEvent
    now = now or timezone.now()
    tz = period.tz
    states = {'not_recorded': 'not recorded', 'due': 'due - not recorded yet', 'upcoming': 'upcoming'}
    qs = (DoseEvent.objects.filter(user=profile, local_date__gte=period.start, local_date__lte=period.end)
          .select_related('medication').order_by('scheduled_for', 'id')[:LIMITS['intake']])
    rows = [[d.scheduled_for.astimezone(tz).isoformat(timespec='minutes'), str(tz), safe(d.medication.name),
             safe(d.medication.strength), f'{d.dose_amount.normalize():f}', d.medication.unit_label,
             states.get(d.state(now), d.status),
             d.recorded_at.astimezone(tz).isoformat(timespec='minutes') if d.recorded_at else ''] for d in qs]
    return _write(['planned_at', 'timezone', 'medicine', 'strength', 'dose', 'dose_unit', 'record', 'recorded_at'],
                  rows), len(rows)


def labs(profile, period):
    from .services import lab_rows
    flags = {'above': 'above lab range', 'below': 'below lab range', 'within': 'within lab range',
             'unknown': 'not compared', 'not_numeric': 'text result'}
    rows = [[r.report.date.isoformat() if r.report.date else '', safe(r.name), safe(r.value_text), safe(r.unit),
             safe(r.range_text), flags.get(r.flag, 'not compared'), 'confirmed lab report (checked by user)']
            for r in lab_rows(profile, period, LIMITS['labs'])]
    return _write(['collected_on', 'test', 'result', 'unit', 'lab_reference_range', 'compared_with_lab_range', 'source'],
                  rows), len(rows)


def sleep(profile, period):
    """Stage 17.1: the sleep diary. Notes are the user's own text (formula-protected)."""
    from backend_2.son.models import ZapisSna
    tz = period.tz
    qs = (ZapisSna.objects.filter(user=profile, local_date__gte=period.start, local_date__lte=period.end)
          .order_by('sleep_start', 'id')[:LIMITS['sleep']])
    rows = [[r.local_date.isoformat(), r.sleep_start.astimezone(tz).isoformat(timespec='minutes'),
             r.woke_at.astimezone(tz).isoformat(timespec='minutes'), str(tz), r.sleep_type, r.duration_minutes,
             r.awake_minutes, r.quality if r.quality is not None else '', r.awakenings if r.awakenings is not None else '',
             safe(r.notes), 'entered by user'] for r in qs]
    return _write(['attributed_date', 'sleep_start', 'woke_at', 'timezone', 'type', 'recorded_minutes', 'awake_minutes',
                   'quality_1_5', 'awakenings', 'notes', 'source'], rows), len(rows)


EXPORTS = {'blood-pressure': blood_pressure, 'intake': intake, 'labs': labs, 'sleep': sleep}
