from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import services
from .forms import HealthProfileForm, MeasurementFilterForm, MeasurementForm
from .models import Measurement
from django.utils.translation import gettext

KIND_META = {
    kind: {
        'unit': spec[0], 'min': float(spec[1]), 'max': float(spec[2]),
        'step': 'any' if spec[3] else '1',
        'value_label': {
            Measurement.Kind.BLOOD_PRESSURE: 'Systolic',
            Measurement.Kind.SLEEP: 'Duration',
            Measurement.Kind.ACTIVITY: 'Duration',
        }.get(kind, Measurement.Kind(kind).label),
    }
    for kind, spec in Measurement.SPEC.items()
}


def own_measurement(request, pk):
    """Only the owner's records resolve; anything else is a 404."""
    return get_object_or_404(Measurement, pk=pk, user=request.user)


@login_required
def overview(request):
    period = services.normalize_period(request.GET.get('period'))
    payload = services.dashboard_payload(request.user, period)
    latest = services.latest_by_kind(request.user)
    return render(request, 'health/overview.html', {
        'period': period,
        'periods': services.PERIOD_LABELS,
        'period_label': services.PERIOD_LABELS[period],
        'latest': latest,
        'latest_cards': [
            (kind, Measurement.Kind(kind).label, latest.get(kind))
            for kind in Measurement.Kind.values
        ],
        'stats': services.period_stats(request.user, period),
        'chart_payload': {'series': payload['series'], 'period_label': payload['period_label'],
                          'timezone': request.user.timezone,
                          'add_url': reverse('health:measurement_add')},
        'recent': Measurement.objects.filter(user=request.user)[:8],
        'total': payload['total_measurements'],
        'profile': services.get_health_profile(request.user),
    })


@login_required
def measurement_list(request):
    form = MeasurementFilterForm(request.GET or None)
    kind = period = ''
    if form.is_valid():
        kind = form.cleaned_data['kind']
        period = form.cleaned_data['period'] or 'all'
    qs = Measurement.objects.filter(user=request.user)
    if kind:
        qs = qs.filter(kind=kind)
    qs = services.filter_period(qs, period or 'all')
    page = Paginator(qs, 20).get_page(request.GET.get('page'))
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'health/measurement_list.html', {
        'form': form, 'page': page, 'query': query.urlencode(),
        'filtered': bool(kind or (period and period != 'all')),
        'total': Measurement.objects.filter(user=request.user).count(),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def measurement_create(request):
    initial = {}
    if request.GET.get('kind') in Measurement.Kind.values:
        initial['kind'] = request.GET['kind']
    form = MeasurementForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        measurement = services.create_measurement(
            request.user, request=request, kind=form.cleaned_data['kind'], **form.service_data())
        messages.success(request, gettext('{get_kind_display} saved.').format(get_kind_display=measurement.get_kind_display()))
        return redirect(_next_url(request, 'health:overview'))
    return render(request, 'health/measurement_form.html', {
        'form': form, 'kind_meta': KIND_META, 'is_edit': False,
        'next': _safe_next(request),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def measurement_edit(request, pk):
    measurement = own_measurement(request, pk)
    form = MeasurementForm(request.POST or None, instance=measurement)
    if request.method == 'POST' and form.is_valid():
        # Re-read the stored record: form validation already mutated the instance.
        fresh = own_measurement(request, pk)
        data = form.service_data()
        # The form works in whole minutes; don't count dropped seconds as a change.
        if data['measured_at'] == fresh.measured_at.replace(second=0, microsecond=0):
            data['measured_at'] = fresh.measured_at
        _, changed = services.update_measurement(fresh, request=request, **data)
        if changed:
            messages.success(request, gettext('Measurement updated. The previous values are kept in its history.'))
        else:
            messages.info(request, gettext('No changes to save.'))
        return redirect(_next_url(request, 'health:measurements'))
    return render(request, 'health/measurement_form.html', {
        'form': form, 'kind_meta': KIND_META, 'is_edit': True, 'measurement': measurement,
        'next': _safe_next(request),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def measurement_delete(request, pk):
    measurement = own_measurement(request, pk)
    if request.method == 'POST':
        services.delete_measurement(measurement, request=request)
        messages.success(request, gettext('Measurement deleted. A record of it remains in its history.'))
        return redirect(_next_url(request, 'health:measurements'))
    return render(request, 'health/measurement_confirm_delete.html', {
        'measurement': measurement, 'next': _safe_next(request),
    })


@login_required
def measurement_history(request, ref):
    revisions = services.history_for(request.user, ref)
    if not revisions.exists():
        raise Http404('No history')
    current = Measurement.objects.filter(pk=ref, user=request.user).first()
    return render(request, 'health/measurement_history.html', {
        'revisions': revisions, 'current': current, 'ref': ref,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def health_profile(request):
    profile = services.get_health_profile(request.user)
    form = HealthProfileForm(request.POST or None, instance=profile)
    if request.method == 'POST' and form.is_valid():
        changed = list(form.changed_data)
        form.save()
        if changed:
            log_action(AuditLog.Action.HEALTH_PROFILE_UPDATE, request=request, fields=changed,
                       source='web')
            messages.success(request, gettext('Health profile saved.'))
        else:
            messages.info(request, gettext('No changes to save.'))
        return redirect('health:profile')
    return render(request, 'health/health_profile.html', {'form': form})


def _safe_next(request):
    """A return path is accepted only if it is a local page inside /app/."""
    target = request.POST.get('next') or request.GET.get('next') or ''
    if target.startswith('/app/') and '//' not in target and '\\' not in target:
        return target
    return ''


def _next_url(request, default_name):
    return _safe_next(request) or reverse(default_name)
