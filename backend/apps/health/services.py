"""Business logic for Personal Health, shared by web views and the API.

Statistics are descriptive only (count, min, average, max, change). The
module never interprets values medically.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Avg, Count, Max, Min
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog

from .models import HealthProfile, Measurement, MeasurementRevision
from django.utils.translation import gettext_lazy

Kind = Measurement.Kind

PERIODS = {'7': 7, '30': 30, '90': 90, 'all': None}
DEFAULT_PERIOD = '30'
PERIOD_LABELS = {'7': gettext_lazy('7 days'), '30': gettext_lazy('30 days'), '90': gettext_lazy('90 days'), 'all': gettext_lazy('All time')}

CHART_KINDS = [Kind.WEIGHT, Kind.BLOOD_PRESSURE, Kind.PULSE, Kind.SLEEP]
MAX_SERIES_POINTS = 1000

EDITABLE_FIELDS = ('value', 'value2', 'activity_type', 'measured_at', 'comment')


# ---------------------------------------------------------------- profile

def get_health_profile(user):
    profile, _ = HealthProfile.objects.get_or_create(user=user)
    return profile


# ---------------------------------------------------------------- periods

def normalize_period(raw):
    return raw if raw in PERIODS else DEFAULT_PERIOD


def period_start(period):
    days = PERIODS[normalize_period(period)]
    if days is None:
        return None
    return timezone.now() - datetime.timedelta(days=days)


def filter_period(queryset, period):
    start = period_start(period)
    return queryset.filter(measured_at__gte=start) if start else queryset


# ---------------------------------------------------------------- CRUD + history

def _record(measurement, action, request=None, changed=None):
    MeasurementRevision.objects.create(
        user=measurement.user,
        measurement=measurement if action != MeasurementRevision.Action.DELETED else None,
        measurement_ref=measurement.pk,
        action=action,
        snapshot=measurement.snapshot(),
        changed_fields=changed or [],
    )
    audit_action = {
        MeasurementRevision.Action.CREATED: AuditLog.Action.MEASUREMENT_CREATE,
        MeasurementRevision.Action.UPDATED: AuditLog.Action.MEASUREMENT_UPDATE,
        MeasurementRevision.Action.DELETED: AuditLog.Action.MEASUREMENT_DELETE,
    }[action]
    # Audit stores the type and id only — never the measured values.
    log_action(audit_action, request=request, user=measurement.user,
               kind=measurement.kind, measurement_id=measurement.pk,
               **({'fields': changed} if changed else {}))


@transaction.atomic
def create_measurement(user, request=None, **data):
    measurement = Measurement(user=user, **data)
    measurement.save()
    _record(measurement, MeasurementRevision.Action.CREATED, request)
    return measurement


@transaction.atomic
def update_measurement(measurement, request=None, **data):
    before = measurement.snapshot()
    for field in EDITABLE_FIELDS:
        if field in data:
            setattr(measurement, field, data[field])
    measurement.save()
    after = measurement.snapshot()
    changed = sorted(k for k in after if after[k] != before[k])
    if changed:
        _record(measurement, MeasurementRevision.Action.UPDATED, request, changed)
    return measurement, changed


@transaction.atomic
def delete_measurement(measurement, request=None):
    _record(measurement, MeasurementRevision.Action.DELETED, request)
    measurement.delete()


def history_for(user, measurement_ref):
    return MeasurementRevision.objects.filter(user=user, measurement_ref=measurement_ref)


# ---------------------------------------------------------------- statistics

def _num(value, places=1):
    if value is None:
        return None
    quant = Decimal(1).scaleb(-places)
    rounded = Decimal(value).quantize(quant, rounding=ROUND_HALF_UP)
    return int(rounded) if places == 0 else float(rounded)


def latest_by_kind(user):
    """Most recent measurement of every kind (dict kind -> Measurement)."""
    latest = {}
    for kind in Kind.values:
        m = Measurement.objects.filter(user=user, kind=kind).order_by('-measured_at', '-id').first()
        if m:
            latest[kind] = m
    return latest


def period_stats(user, period):
    """Descriptive statistics per kind for the period. Kinds without data are omitted."""
    qs = filter_period(Measurement.objects.filter(user=user), period)
    rows = qs.values('kind').annotate(
        count=Count('id'), min=Min('value'), max=Max('value'), avg=Avg('value'),
        min2=Min('value2'), max2=Max('value2'), avg2=Avg('value2'),
    )
    stats = {}
    for row in rows:
        kind = row['kind']
        places = Measurement.SPEC[kind][3]
        ordered = qs.filter(kind=kind).order_by('measured_at', 'id')
        first, last = ordered.first(), ordered.last()
        item = {
            'kind': kind,
            'label': Kind(kind).label,
            'unit': Measurement.unit_for(kind),
            'places': places,
            'count': row['count'],
            'min': _num(row['min'], places),
            'max': _num(row['max'], places),
            'avg': _num(row['avg'], max(places, 1)),
            'change': _num(last.value - first.value, places) if row['count'] > 1 else None,
            'first_at': first.measured_at,
            'last_at': last.measured_at,
        }
        if kind == Kind.BLOOD_PRESSURE:
            item.update({
                'min2': _num(row['min2'], 0), 'max2': _num(row['max2'], 0),
                'avg2': _num(row['avg2'], 1),
                'change2': (_num(last.value2 - first.value2, 0)
                            if row['count'] > 1 and first.value2 is not None
                            and last.value2 is not None else None),
            })
        if kind == Kind.ACTIVITY:
            item['total'] = _num(sum((m.value for m in qs.filter(kind=kind)), Decimal(0)), 0)
        stats[kind] = item
    return [stats[k] for k in Kind.values if k in stats]


def chart_series(user, period):
    """Points for the four charts, oldest first."""
    qs = filter_period(Measurement.objects.filter(user=user, kind__in=CHART_KINDS), period)
    series = {kind: [] for kind in CHART_KINDS}
    for m in qs.order_by('measured_at', 'id').only('kind', 'value', 'value2', 'measured_at')[:MAX_SERIES_POINTS * 4]:
        points = series[m.kind]
        if len(points) >= MAX_SERIES_POINTS:
            continue
        point = {'t': m.measured_at.isoformat(), 'v': float(m.value)}
        if m.kind == Kind.BLOOD_PRESSURE:
            point['v2'] = float(m.value2) if m.value2 is not None else None
        points.append(point)
    return {
        kind: {'label': Kind(kind).label, 'unit': Measurement.unit_for(kind), 'points': points}
        for kind, points in series.items()
    }


def dashboard_payload(user, period):
    period = normalize_period(period)
    latest = latest_by_kind(user)
    return {
        'period': period,
        'period_label': PERIOD_LABELS[period],
        'latest': {
            kind: {
                'id': m.pk, 'value': float(m.value),
                'value2': float(m.value2) if m.value2 is not None else None,
                'display': m.display_value, 'unit': m.unit,
                'measured_at': m.measured_at.isoformat(),
            } for kind, m in latest.items()
        },
        'stats': [{**s, 'first_at': s['first_at'].isoformat(), 'last_at': s['last_at'].isoformat()}
                  for s in period_stats(user, period)],
        'series': chart_series(user, period),
        'total_measurements': Measurement.objects.filter(user=user).count(),
    }
