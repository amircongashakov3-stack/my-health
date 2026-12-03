"""Which medical records may go into ONE AI request — chosen by the user.

Rules
* Nothing is included unless the user selected it for this message.
* Records come only from the OPEN medical profile (own or an authorised
  family profile resolved by Family Health); a selected id that is not a
  record of that profile — or not confirmed — rejects the whole request
  (it is never silently replaced).
* Only CONFIRMED data: lab results of confirmed reports that the user ticked
  as checked; items of confirmed prescriptions that were checked. Drafts and
  OCR text (``recognised_text``, ``source_text``) are never used.
* Minimisation: no names, e-mail, date of birth, address, doctor or clinic
  names, lab names, document titles, notes, file paths or database ids. Each
  record gets an opaque code (``L1``, ``P2``…) that is mapped back on the
  server only. Free-text instructions are shortened and scrubbed of e-mail
  addresses, phone numbers and links.
* Size limit: ``AI_ASSISTANT_MAX_CONTEXT_CHARS``; oldest history is dropped
  first and the user is told.
"""

import datetime
import json
import re
from dataclasses import dataclass, field

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext
from apps.core.i18n import ldate

MAX_REPORTS = 3
MAX_PRESCRIPTIONS = 3
HISTORY_PER_TEST = 5
INTAKE_DAYS = 7
BP_DAYS = 30
BP_MAX = 30
APPOINTMENTS_MAX = 10
FLAGS = {'above': "above the laboratory's own range", 'below': "below the laboratory's own range",
         'within': "within the laboratory's own range",
         'unknown': 'not compared (no range printed by the laboratory, or not comparable)',
         'not_numeric': 'text result, not compared'}
BOOL_KEYS = ('medications', 'intake', 'blood_pressure', 'appointments', 'lab_history')
LIST_KEYS = ('lab_reports', 'prescriptions')


class ContextError(Exception):
    """The selection is invalid or not authorised (message safe to show)."""


@dataclass
class Selection:
    lab_reports: list = field(default_factory=list)
    prescriptions: list = field(default_factory=list)
    medications: bool = False
    intake: bool = False
    blood_pressure: bool = False
    appointments: bool = False
    lab_history: bool = False

    @property
    def empty(self):
        return not (self.lab_reports or self.prescriptions or self.medications or self.intake
                    or self.blood_pressure or self.appointments)

    def as_dict(self):
        return {k: getattr(self, k) for k in LIST_KEYS + BOOL_KEYS}


@dataclass
class Context:
    records: dict = field(default_factory=dict)      # what is sent (by category)
    refs: list = field(default_factory=list)         # (source_type, object_id, code, label)
    truncated: list = field(default_factory=list)    # categories shortened for size

    @property
    def codes(self):
        return {code: (source, obj_id, label) for source, obj_id, code, label in self.refs}

    def to_json(self):
        return json.dumps(self.records, ensure_ascii=False, separators=(',', ':'))


def _truthy(value):
    return value is True or (isinstance(value, str) and value.lower() in ('1', 'true', 'on', 'yes'))


def _ids(value, limit, name):
    if value in (None, '', []):
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for item in items:
        if isinstance(item, bool) or not (isinstance(item, int) or (isinstance(item, str) and item.isdigit())):
            raise ContextError(gettext('Invalid {name} selection.').format(name=name))
        if int(item) not in out:
            out.append(int(item))
    if len(out) > limit:
        raise ContextError(gettext('Choose at most {limit} {replace}.').format(limit=limit, replace=name.replace("_", " ")))
    return out


def parse_selection(data):
    """From a dict (API JSON) or a QueryDict (web form)."""
    data = data or {}
    getlist = getattr(data, 'getlist', None)
    known = set(LIST_KEYS + BOOL_KEYS)
    if not getlist:
        unknown = set(data) - known
        if unknown:
            raise ContextError(gettext('Unknown context type: {join}.').format(join=", ".join(sorted(unknown))))
    get = (lambda k: getlist(k)) if getlist else (lambda k: data.get(k))
    return Selection(
        lab_reports=_ids(get('lab_reports'), MAX_REPORTS, 'lab_reports'),
        prescriptions=_ids(get('prescriptions'), MAX_PRESCRIPTIONS, 'prescriptions'),
        **{k: _truthy((get(k) or [None])[-1] if getlist else get(k)) for k in BOOL_KEYS})


_EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
_URL = re.compile(r'(https?://|www\.)\S+', re.IGNORECASE)
_PHONE = re.compile(r'\+?\d[\d\s().-]{6,}\d')


def scrub(text, limit=200):
    text = re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', ' ', text or '')
    text = _EMAIL.sub('[removed]', text)
    text = _URL.sub('[removed]', text)
    text = _PHONE.sub('[removed]', text)
    return re.sub(r'\s+', ' ', text).strip()[:limit]


def _tz(profile):
    from apps.reminders.services import user_tz
    return user_tz(profile)


def _local(dt, tz):
    return dt.astimezone(tz).strftime('%Y-%m-%d %H:%M') if dt else None


# ------------------------------------------------------------------ what the user can choose

def confirmed_lab_reports(profile):
    from apps.reports.models import LabReport
    return (LabReport.objects.filter(user=profile, status=LabReport.Status.CONFIRMED, results__verified=True)
            .distinct().order_by('-collected_on', '-created_at'))


def confirmed_prescriptions(profile):
    from apps.prescriptions.models import Prescription
    return (Prescription.objects.filter(user=profile, status=Prescription.Status.CONFIRMED, items__verified=True)
            .distinct().order_by('-issued_on', '-created_at'))


def available(profile, now=None):
    """Choices shown in the context selector (labels only, nothing is sent)."""
    from apps.doctors.models import Appointment
    from apps.health.models import Measurement
    from apps.medicines.models import Medication
    from apps.reminders.models import DoseEvent
    now = now or timezone.now()
    return {
        'lab_reports': [{'id': r.pk, 'label': f'{r.display_title} — {r.results.filter(verified=True).count()} '
                                              f'checked result(s)'} for r in confirmed_lab_reports(profile)[:20]],
        'prescriptions': [{'id': p.pk, 'label': p.display_title + (f' ({ldate(p.issued_on)})' if p.issued_on else '')}
                          for p in confirmed_prescriptions(profile)[:20]],
        'medications': Medication.objects.filter(user=profile).exclude(status=Medication.Status.COMPLETED).count(),
        'intake': DoseEvent.objects.filter(user=profile, scheduled_for__lte=now,
                                           scheduled_for__gte=now - datetime.timedelta(days=INTAKE_DAYS)).count(),
        'blood_pressure': Measurement.objects.filter(
            user=profile, kind=Measurement.Kind.BLOOD_PRESSURE,
            measured_at__gte=now - datetime.timedelta(days=BP_DAYS)).count(),
        'appointments': Appointment.objects.filter(patient=profile).count(),
    }


# ------------------------------------------------------------------ building the payload

class _Codes:
    def __init__(self):
        self.counters = {}

    def next(self, prefix):
        self.counters[prefix] = self.counters.get(prefix, 0) + 1
        return f'{prefix}{self.counters[prefix]}'


def build(profile, selection, now=None):
    from apps.doctors.models import Appointment
    from apps.health.models import Measurement
    from apps.medicines.models import Medication
    from apps.prescriptions.models import PrescriptionItem
    from apps.reminders.models import DoseEvent
    from apps.reminders.services import ensure_doses
    from apps.reports.models import LabResult
    from apps.reports.models import unit_key
    now = now or timezone.now()
    tz = _tz(profile)
    ctx, codes = Context(), _Codes()

    def add(category, source, obj_id, prefix, label, record):
        code = codes.next(prefix)
        ctx.refs.append((source, obj_id, code, label[:200]))
        ctx.records.setdefault(category, []).append({'ref': code, **record})

    # Lab results — confirmed reports of THIS profile, checked rows only.
    if selection.lab_reports:
        reports = list(confirmed_lab_reports(profile).filter(pk__in=selection.lab_reports))
        if len(reports) != len(selection.lab_reports):
            raise ContextError(gettext('A selected lab report is not a confirmed report of this profile.'))
        seen = set()
        for report in reports:
            day = report.date.isoformat() if report.date else None
            for r in report.results.filter(verified=True).select_related('analyte'):
                seen.add(r.pk)
                add('lab_results', 'lab_result', r.pk, 'L', f'{r.name} {r.value_text} {r.unit}'.strip() + f' ({day})',
                    {'test': scrub(r.name, 160), 'result': r.value_text, 'unit': r.unit or None,
                     'lab_reference_range': r.range_text or None, 'position': FLAGS.get(r.flag, FLAGS['unknown']),
                     'collected': day})
        if selection.lab_history:
            for report in reports:
                for r in report.results.filter(verified=True).exclude(analyte=None):
                    earlier = (LabResult.objects.filter(report__user=profile, report__status='confirmed', verified=True,
                                                        analyte_id=r.analyte_id)
                               .exclude(pk__in=seen).select_related('report')
                               .order_by('-report__collected_on', '-report__created_at')[:HISTORY_PER_TEST])
                    for h in earlier:
                        if unit_key(h.unit) != unit_key(r.unit):      # never mix units
                            continue
                        seen.add(h.pk)
                        day = h.report.date.isoformat() if h.report.date else None
                        add('lab_history', 'lab_result', h.pk, 'H', f'{h.name} {h.value_text} {h.unit} ({day})',
                            {'test': scrub(h.name, 160), 'result': h.value_text, 'unit': h.unit or None,
                             'lab_reference_range': h.range_text or None,
                             'position': FLAGS.get(h.flag, FLAGS['unknown']), 'collected': day})

    if selection.prescriptions:
        prescriptions = list(confirmed_prescriptions(profile).filter(pk__in=selection.prescriptions))
        if len(prescriptions) != len(selection.prescriptions):
            raise ContextError(gettext('A selected prescription is not a confirmed prescription of this profile.'))
        for p in prescriptions:
            for item in PrescriptionItem.objects.filter(prescription=p, verified=True):
                add('prescription_items', 'prescription_item', item.pk, 'P',
                    f'{item.medicine_name} {item.strength}'.strip(),
                    {'medicine': scrub(item.medicine_name, 160), 'strength': item.strength or None,
                     'form': item.get_form_display() if item.form else None,
                     'instructions_as_written': scrub(item.instructions) or None,
                     'quantity': scrub(item.quantity, 60) or None, 'duration': scrub(item.duration, 60) or None,
                     'issued': p.issued_on.isoformat() if p.issued_on else None})

    if selection.medications:
        for m in (Medication.objects.filter(user=profile).exclude(status=Medication.Status.COMPLETED)
                  .prefetch_related('schedules').order_by('name')):
            schedules = [{'time': s.time_of_day.strftime('%H:%M'), 'amount': f'{s.dose_amount.normalize():f}',
                          'unit': m.unit_label, 'days': s.weekday_label} for s in m.schedules.all()]
            add('medications', 'medication', m.pk, 'M', m.display_name,
                {'name': scrub(m.name, 160), 'strength': m.strength or None,
                 'form': m.get_form_display() if m.form else None, 'status': m.get_status_display(),
                 'instructions_as_entered': scrub(m.instructions) or None, 'schedule': schedules,
                 'source': m.get_source_display(),
                 'details_confirmed_against_prescription': (bool(m.details_confirmed_at)
                                                            if m.source == Medication.Source.PRESCRIPTION else None)})

    if selection.intake:
        ensure_doses(profile, now)
        doses = (DoseEvent.objects.filter(user=profile, scheduled_for__lte=now,
                                          scheduled_for__gte=now - datetime.timedelta(days=INTAKE_DAYS))
                 .select_related('medication').order_by('-scheduled_for')[:80])
        for d in doses:
            state = d.state(now)
            add('intake_history', 'dose', d.pk, 'D', f'{d.medication.display_name} {_local(d.scheduled_for, tz)}',
                {'medicine': scrub(d.medication.name, 160), 'scheduled_local': _local(d.scheduled_for, tz),
                 'recorded_status': {'not_recorded': 'not recorded', 'due': 'due now, not recorded yet'}.get(state, state)})

    if selection.blood_pressure:
        readings = (Measurement.objects.filter(user=profile, kind=Measurement.Kind.BLOOD_PRESSURE,
                                               measured_at__gte=now - datetime.timedelta(days=BP_DAYS))
                    .order_by('-measured_at')[:BP_MAX])
        for b in readings:
            add('blood_pressure', 'blood_pressure', b.pk, 'B', f'{b.display_value} mmHg ({_local(b.measured_at, tz)})',
                {'systolic': int(b.value), 'diastolic': int(b.value2) if b.value2 is not None else None,
                 'unit': 'mmHg', 'measured_local': _local(b.measured_at, tz)})

    if selection.appointments:
        for a in (Appointment.objects.filter(patient=profile).select_related('doctor__source')
                  .prefetch_related('doctor__specialties').order_by('-starts_at')[:APPOINTMENTS_MAX]):
            specialties = [s.name for s in a.doctor.specialties.all()]
            add('appointments', 'appointment', a.pk, 'A',
                f'{", ".join(specialties) or "Doctor"} — {a.get_status_display()} ({_local(a.starts_at, tz)})',
                {'specialties': specialties, 'kind': a.get_kind_display(), 'status': a.get_status_display(),
                 'starts_local': _local(a.starts_at, tz), 'simulated_demo_provider': a.is_simulated})

    _fit(ctx)
    return ctx


def _fit(ctx):
    limit = settings.AI_ASSISTANT_MAX_CONTEXT_CHARS
    selected = set(ctx.records)
    order = ['lab_history', 'intake_history', 'blood_pressure', 'appointments', 'medications', 'prescription_items',
             'lab_results']
    while len(ctx.to_json()) > limit:
        category = next((c for c in order if ctx.records.get(c)), None)
        if category is None:
            break
        dropped = ctx.records[category].pop()          # lists are newest first → drop the oldest
        ctx.refs = [r for r in ctx.refs if r[2] != dropped['ref']]
        if category not in ctx.truncated:
            ctx.truncated.append(category)
        if not ctx.records[category]:
            del ctx.records[category]
    emptied = selected - set(ctx.records) - {'lab_history'}
    if len(ctx.to_json()) > limit or emptied:
        # Never send a request that silently lost a whole category the user chose.
        raise ContextError(gettext('The selected records are too large to send. Select fewer records.'))
