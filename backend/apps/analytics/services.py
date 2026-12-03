"""Health analytics — deterministic statistics from existing records.

Everything is computed with the database (Django ORM aggregation) from the
OPEN medical profile only (``profile`` = ``request.user`` resolved by Family
Health). No AI, no scores, no risk estimates, no unit conversion, no
interpolation of missing values, no invented data.

Formulas (also shown on the pages)
* Blood pressure / pulse: count, arithmetic mean, minimum, maximum of the
  readings recorded in the period; "change" = mean of this period − mean of
  the previous period of the same length (only when both have readings).
* Medication doses in the period (by scheduled time), classified from the
  stored dose records with the Stage 5 states:
    taken      = recorded as taken
    skipped    = recorded as skipped ("missed" — the user recorded it)
    unrecorded = time passed (more than the 2-hour due window) and nothing
                 recorded — NOT counted as missed (we do not know)
    open       = due now or upcoming (future) — excluded from every %.
  completed = taken + skipped + unrecorded
  Taken share of completed doses     = taken / completed × 100
  Adherence among recorded doses     = taken / (taken + skipped) × 100
  A percentage is "—" (None) when its denominator is 0.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Avg, Count, Max, Min, Q
from django.db.models.functions import TruncMonth, TruncWeek
from django.utils import timezone

PCT = Decimal('0.1')


def _round(value, places=1):
    if value is None:
        return None
    return float(Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def pct(numerator, denominator):
    if not denominator:
        return None
    return float((Decimal(numerator) * 100 / Decimal(denominator)).quantize(PCT, rounding=ROUND_HALF_UP))


# ================================================================== blood pressure & pulse

def _measurements(profile, period, kind):
    from apps.health.models import Measurement
    return Measurement.objects.filter(user=profile, kind=kind, measured_at__gte=period.start_dt,
                                      measured_at__lt=period.end_dt)


def _bp_aggregate(profile, period):
    from apps.health.models import Measurement
    bp = _measurements(profile, period, Measurement.Kind.BLOOD_PRESSURE).aggregate(
        count=Count('id'), sys_avg=Avg('value'), sys_min=Min('value'), sys_max=Max('value'),
        dia_avg=Avg('value2'), dia_min=Min('value2'), dia_max=Max('value2'))
    pulse = _measurements(profile, period, Measurement.Kind.PULSE).aggregate(
        count=Count('id'), avg=Avg('value'), min=Min('value'), max=Max('value'))
    return bp, pulse


def blood_pressure(profile, period, with_series=True):
    from apps.health.models import Measurement
    bp, pulse = _bp_aggregate(profile, period)
    prev_bp, prev_pulse = _bp_aggregate(profile, period.previous())

    def change(cur, prev):
        return _round(cur - prev, 1) if cur is not None and prev is not None else None

    data = {
        'unit': 'mmHg', 'pulse_unit': 'bpm',
        'count': bp['count'],
        'systolic': {'avg': _round(bp['sys_avg']), 'min': _round(bp['sys_min'], 0), 'max': _round(bp['sys_max'], 0),
                     'change_vs_previous': change(bp['sys_avg'], prev_bp['sys_avg'])},
        'diastolic': {'avg': _round(bp['dia_avg']), 'min': _round(bp['dia_min'], 0), 'max': _round(bp['dia_max'], 0),
                      'change_vs_previous': change(bp['dia_avg'], prev_bp['dia_avg'])},
        'pulse': {'count': pulse['count'], 'avg': _round(pulse['avg']), 'min': _round(pulse['min'], 0),
                  'max': _round(pulse['max'], 0), 'change_vs_previous': change(pulse['avg'], prev_pulse['avg'])},
        'previous': {'start': period.previous().start.isoformat(), 'end': period.previous().end.isoformat(),
                     'count': prev_bp['count'], 'pulse_count': prev_pulse['count']},
    }
    if with_series:
        readings = list(_measurements(profile, period, Measurement.Kind.BLOOD_PRESSURE)
                        .order_by('measured_at', 'id').values('id', 'measured_at', 'value', 'value2', 'comment')[:2000])
        pulses = list(_measurements(profile, period, Measurement.Kind.PULSE)
                      .order_by('measured_at', 'id').values('id', 'measured_at', 'value')[:2000])
        data['readings'] = [{'id': r['id'], 'measured_at': r['measured_at'], 'systolic': int(r['value']),
                             'diastolic': int(r['value2']) if r['value2'] is not None else None}
                            for r in readings]
        data['pulse_readings'] = [{'id': r['id'], 'measured_at': r['measured_at'], 'pulse': int(r['value'])}
                                  for r in pulses]
    return data


def bp_chart_payload(data, profile):
    """For static/js/health-charts.js — recorded points only, never interpolated."""
    def pts(rows, key):
        return [{'t': r['measured_at'].isoformat(), 'v': r[key]} for r in rows if r.get(key) is not None]
    return {'timezone': getattr(profile, 'timezone', '') or 'UTC', 'add_url': '/app/my-health/measurements/add/',
            'series': {'systolic': {'label': 'Systolic', 'unit': 'mmHg', 'points': pts(data['readings'], 'systolic')},
                       'diastolic': {'label': 'Diastolic', 'unit': 'mmHg', 'points': pts(data['readings'], 'diastolic')},
                       'pulse': {'label': 'Pulse', 'unit': 'bpm', 'points': pts(data['pulse_readings'], 'pulse')}}}


# ================================================================== medication adherence

def _dose_classes(now):
    from apps.reminders.models import DUE_WINDOW
    past = now - DUE_WINDOW
    return {
        'taken': Q(status='taken'),
        'skipped': Q(status='skipped'),
        'unrecorded': Q(status='pending') & Q(scheduled_for__lte=past) & (Q(snoozed_until__isnull=True) |
                                                                           Q(snoozed_until__lte=past)),
        'open': Q(status='pending') & (Q(scheduled_for__gt=past) | Q(snoozed_until__gt=past)),
    }


def _counts(qs, now):
    return qs.aggregate(scheduled=Count('id'), **{k: Count('id', filter=q) for k, q in _dose_classes(now).items()})


def _finish(row):
    completed = row['taken'] + row['skipped'] + row['unrecorded']
    row['completed'] = completed
    row['taken_share_pct'] = pct(row['taken'], completed)
    row['recorded_adherence_pct'] = pct(row['taken'], row['taken'] + row['skipped'])
    return row


def medications(profile, period, now=None, buckets='day'):
    """Dose statistics of the period. Reads dose records only — never changes them."""
    from apps.medicines.models import Medication
    from apps.reminders.models import DoseEvent
    from apps.reminders.services import ensure_doses
    now = now or timezone.now()
    ensure_doses(profile, now)            # existing service: creates missing planned doses only, never records any
    doses = DoseEvent.objects.filter(user=profile, local_date__gte=period.start, local_date__lte=period.end)
    total = _finish(_counts(doses, now))
    classes = _dose_classes(now)
    per_med = []
    for row in (doses.values('medication_id', 'medication__name', 'medication__strength', 'medication__status')
                .annotate(scheduled=Count('id'), **{k: Count('id', filter=q) for k, q in classes.items()})
                .order_by('medication__name')):
        per_med.append(_finish({'medication_id': row['medication_id'],
                                'name': f"{row['medication__name']} {row['medication__strength']}".strip(),
                                'status': row['medication__status'],
                                **{k: row[k] for k in ('scheduled', 'taken', 'skipped', 'unrecorded', 'open')}}))
    trunc = {'day': None, 'week': TruncWeek('local_date'), 'month': TruncMonth('local_date')}[buckets]
    rows = []
    group_qs = (doses.values('local_date') if trunc is None else doses.annotate(bucket=trunc).values('bucket'))
    for row in group_qs.annotate(scheduled=Count('id'), **{k: Count('id', filter=q) for k, q in classes.items()}) \
            .order_by('local_date' if trunc is None else 'bucket'):
        key = row.get('local_date') or row.get('bucket')
        if isinstance(key, datetime.datetime):
            key = key.date()
        rows.append(_finish({'bucket': key, **{k: row[k] for k in ('scheduled', 'taken', 'skipped', 'unrecorded',
                                                                    'open')}}))
    schedules = {s: Medication.objects.filter(user=profile, status=s).count() for s in Medication.Status.values}
    return {'totals': total, 'per_medication': per_med, 'buckets': rows, 'bucket_size': buckets,
            'schedules': schedules}


# ================================================================== laboratory

def labs(profile, period, analyte_id=None):
    """Confirmed reports and checked results only (Stage 7 rules: lab's own
    range, no conversion, a test history = same name AND unit)."""
    from apps.reports import services as lab_services
    from apps.reports.models import LabAnalyte, LabReport
    reports = (LabReport.objects.filter(user=profile, status=LabReport.Status.CONFIRMED)
               .filter(Q(collected_on__gte=period.start, collected_on__lte=period.end) |
                       Q(collected_on__isnull=True, created_at__gte=period.start_dt, created_at__lt=period.end_dt))
               .annotate(checked=Count('results', filter=Q(results__verified=True)),
                         above=Count('results', filter=Q(results__verified=True, results__flag='above')),
                         below=Count('results', filter=Q(results__verified=True, results__flag='below')),
                         unknown=Count('results', filter=Q(results__verified=True, results__flag__in=['unknown', 'not_numeric'])))
               .order_by('-collected_on', '-created_at'))
    results = lab_services.confirmed_results(profile).filter(
        Q(report__collected_on__gte=period.start, report__collected_on__lte=period.end) |
        Q(report__collected_on__isnull=True, report__created_at__gte=period.start_dt, report__created_at__lt=period.end_dt))
    analytes = []
    for row in (results.exclude(analyte=None).values('analyte_id', 'analyte__name', 'analyte__unit')
                .annotate(count=Count('id'), above=Count('id', filter=Q(flag='above')),
                          below=Count('id', filter=Q(flag='below')), within=Count('id', filter=Q(flag='within')),
                          unknown=Count('id', filter=Q(flag__in=['unknown', 'not_numeric'])))
                .order_by('analyte__name')):
        analytes.append({'id': row['analyte_id'], 'name': row['analyte__name'], 'unit': row['analyte__unit'],
                         'count': row['count'], 'above': row['above'], 'below': row['below'],
                         'within': row['within'], 'unknown': row['unknown']})
    data = {'reports': [{'id': r.pk, 'title': r.display_title, 'collected_on': r.collected_on,
                         'confirmed_at': r.confirmed_at, 'checked_results': r.checked, 'above': r.above,
                         'below': r.below, 'not_compared': r.unknown} for r in reports],
            'analytes': analytes, 'ungrouped_results': results.filter(analyte=None).count(),
            'drafts_not_counted': LabReport.objects.filter(user=profile).exclude(status='confirmed').count()}
    if analyte_id is not None:
        analyte = LabAnalyte.objects.filter(pk=analyte_id, user=profile).first()
        if analyte is None:
            raise LookupError
        points = [p for p in lab_services.series(profile, analyte)
                  if p['date'] and period.start.isoformat() <= p['date'] <= period.end.isoformat()]
        data['analyte'] = {'id': analyte.pk, 'name': analyte.name, 'unit': analyte.unit, 'points': points}
    return data


def lab_rows(profile, period, limit=5000):
    from apps.reports import services as lab_services
    return list(lab_services.confirmed_results(profile).filter(
        Q(report__collected_on__gte=period.start, report__collected_on__lte=period.end) |
        Q(report__collected_on__isnull=True, report__created_at__gte=period.start_dt, report__created_at__lt=period.end_dt))
        .order_by('report__collected_on', 'report__created_at', 'position')[:limit])


# ================================================================== prescriptions

def prescriptions(profile, period):
    from apps.medicines.models import Medication
    from apps.prescriptions.models import Prescription
    base = Prescription.objects.filter(user=profile, created_at__gte=period.start_dt, created_at__lt=period.end_dt)
    confirmed = (base.filter(status=Prescription.Status.CONFIRMED)
                 .annotate(items_checked=Count('items', filter=Q(items__verified=True), distinct=True),
                           linked=Count('items__medications', distinct=True))
                 .order_by('-created_at'))
    meds = Medication.objects.filter(user=profile)
    return {
        'confirmed_count': confirmed.count(),
        'awaiting_review': base.exclude(status=Prescription.Status.CONFIRMED).count(),
        'history': [{'id': p.pk, 'title': p.display_title, 'created_at': p.created_at, 'issued_on': p.issued_on,
                     'confirmed_at': p.confirmed_at, 'items_checked': p.items_checked, 'linked_medications': p.linked}
                    for p in confirmed],
        'schedules': {'active': meds.filter(status=Medication.Status.ACTIVE).count(),
                      'paused': meds.filter(status=Medication.Status.PAUSED).count(),
                      'completed': meds.filter(status=Medication.Status.COMPLETED).count(),
                      'from_prescriptions': meds.filter(source=Medication.Source.PRESCRIPTION).count()},
    }


# ================================================================== appointments

def appointments(profile, period):
    from apps.doctors.models import Appointment
    qs = (Appointment.objects.filter(patient=profile, starts_at__gte=period.start_dt, starts_at__lt=period.end_dt)
          .select_related('doctor__source').prefetch_related('doctor__specialties').order_by('-starts_at'))
    counts = qs.aggregate(
        total=Count('id'), simulated=Count('id', filter=Q(is_simulated=True)),
        **{s: Count('id', filter=Q(status=s, is_simulated=False)) for s in Appointment.Status.values})
    visited = {}
    history = []
    for a in qs:
        specialties = [s.label for s in a.doctor.specialties.all()]
        if a.status == 'completed' and not a.is_simulated:
            for name in specialties:
                visited[name] = visited.get(name, 0) + 1
        history.append({'id': a.pk, 'starts_at': a.starts_at, 'status': a.status, 'status_label': a.get_status_display(),
                        'doctor': a.doctor.full_name, 'specialties': specialties, 'kind': a.get_kind_display(),
                        'demo': a.is_simulated or a.doctor.is_demo})
    return {'counts': counts, 'specialties_visited': sorted(visited.items()), 'history': history}


# ================================================================== overview

def sleep(profile, period, now=None):
    """Stage 17.1: sleep statistics for the period (local days in the profile's time zone)."""
    from backend_2.son import servisy
    return servisy.statistika(profile, period.start, period.end, now)


def overview(profile, period, now=None):
    bp = blood_pressure(profile, period, with_series=False)
    sl = sleep(profile, period, now)
    meds = medications(profile, period, now)
    lab = labs(profile, period)
    rx = prescriptions(profile, period)
    appts = appointments(profile, period)
    return {'period': period.as_dict(), 'blood_pressure': bp, 'medications': {k: meds[k] for k in ('totals', 'schedules')},
            'labs': {'reports': len(lab['reports']), 'tests': len(lab['analytes']),
                     'drafts_not_counted': lab['drafts_not_counted']},
            'prescriptions': {k: rx[k] for k in ('confirmed_count', 'awaiting_review', 'schedules')},
            'appointments': appts['counts'],
            'sleep': {k: sl[k] for k in ('recorded_days', 'missing_days', 'avg_minutes', 'within_days', 'below_days',
                                         'quality_avg')}}
