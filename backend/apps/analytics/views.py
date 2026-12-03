"""Health Analytics pages (namespace ``analytics`` — a MEDICAL namespace).

``request.user`` is the open medical profile, resolved and authorised by the
Family Health middleware on EVERY request (revocation is immediate);
``request.account`` is the person. Exports are generated on demand from the
current authorised records — nothing is stored, so an earlier report can never
bypass a revoked permission. (Files already downloaded to a device cannot be
revoked remotely.)
"""

import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.prescriptions.views import _private_headers

from . import csv_export, period as periods, report, services
from django.utils.translation import gettext
from apps.core.i18n import ldate
from backend_2.permissions import EksportZapreshen, proverit_pravo_eksporta


class ExportLimited(Exception):
    pass


def _account(request):
    return getattr(request, 'account', request.user)


def get_period(request, params=None):
    params = params if params is not None else request.GET
    try:
        return periods.parse(params, request.user), None
    except periods.PeriodError as exc:
        return periods.parse({}, request.user), str(exc)


def _base(request, active, **extra):
    period, error = get_period(request)
    if error:
        messages.error(request, error)
    ctx = {'period': period, 'presets': periods.PRESETS.items(), 'active': active,
           'query': request.GET.urlencode(), 'period_error': error,
           'start_value': request.GET.get('start', period.start.isoformat()),
           'end_value': request.GET.get('end', period.end.isoformat())}
    ctx.update(extra)
    return ctx


def check_export_limit(account, now=None):
    now = now or timezone.now()
    recent = AuditLog.objects.filter(action=AuditLog.Action.REPORT_EXPORT, created_at__gte=now - datetime.timedelta(hours=1))
    recent = recent.filter(actor=account) | recent.filter(actor__isnull=True, user=account)
    if recent.count() >= settings.ANALYTICS_EXPORTS_PER_HOUR:
        raise ExportLimited(gettext('Export limit reached ({ANALYTICS_EXPORTS_PER_HOUR} per hour). Try again later.').format(ANALYTICS_EXPORTS_PER_HOUR=settings.ANALYTICS_EXPORTS_PER_HOUR))


def download(content, content_type, name):
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    response['Pragma'] = 'no-cache'
    return _private_headers(response)


# ------------------------------------------------------------------ pages

@login_required
def dashboard(request):
    ctx = _base(request, 'overview')
    ctx['data'] = services.overview(request.user, ctx['period'])
    return render(request, 'analytics/dashboard.html', ctx)


@login_required
def blood_pressure(request):
    ctx = _base(request, 'blood_pressure')
    data = services.blood_pressure(request.user, ctx['period'])
    ctx.update(data=data, chart_payload=services.bp_chart_payload(data, request.user))
    return render(request, 'analytics/blood_pressure.html', ctx)


@login_required
def sleep(request):
    from backend_2.son import rekomendacii as rek
    from backend_2.son import servisy
    ctx = _base(request, 'sleep')
    data = services.sleep(request.user, ctx['period'])
    rec = rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(request.user))
    ctx.update(data=data, chart_payload=servisy.dannye_grafikov(data), rec=rec,
               target=rek.cel_v_minutah(servisy.poluchit_plan(request.user), rec))
    return render(request, 'analytics/sleep.html', ctx)


@login_required
def medications(request):
    ctx = _base(request, 'medications')
    size = request.GET.get('by', 'day')
    size = size if size in ('day', 'week', 'month') else 'day'
    data = services.medications(request.user, ctx['period'], buckets=size)
    bars = [{'label': (ldate(b['bucket'], 'j M') if size != 'month' else ldate(b['bucket'], 'M Y')),
             'value': b['taken_share_pct'],
             'detail': gettext('{value} taken, {value2} skipped, {value3} not recorded of {value4} past doses').format(value=b['taken'], value2=b['skipped'], value3=b['unrecorded'], value4=b['completed'])} for b in data['buckets']]
    ctx.update(data=data, by=size, bucket_options=('day', 'week', 'month'), bars={'title': gettext('Taken share of past doses (%)'), 'bars': bars[-60:]})
    return render(request, 'analytics/medications.html', ctx)


@login_required
def labs(request):
    ctx = _base(request, 'labs')
    analyte = request.GET.get('analyte')
    if analyte is not None and not analyte.isdigit():
        raise Http404
    try:
        data = services.labs(request.user, ctx['period'], int(analyte) if analyte else None)
    except LookupError:
        raise Http404
    ctx.update(data=data, chart=({'name': data['analyte']['name'], 'unit': data['analyte']['unit'],
                                  'points': data['analyte']['points']} if 'analyte' in data else None),
               chart_id=data['analyte']['id'] if 'analyte' in data else None)
    return render(request, 'analytics/labs.html', ctx)


@login_required
def prescriptions(request):
    ctx = _base(request, 'prescriptions')
    ctx['data'] = services.prescriptions(request.user, ctx['period'])
    return render(request, 'analytics/prescriptions.html', ctx)


@login_required
def appointments(request):
    ctx = _base(request, 'appointments')
    ctx['data'] = services.appointments(request.user, ctx['period'])
    return render(request, 'analytics/appointments.html', ctx)


# ------------------------------------------------------------------ report builder & exports

@login_required
def report_builder(request):
    ctx = _base(request, 'report', sections=report.SECTIONS)
    try:
        selected = report.parse_sections(request.GET)
    except report.ReportError as exc:
        messages.error(request, str(exc))
        selected = list(report.DEFAULT_SECTIONS)
    ctx['selected'] = selected
    if request.GET.get('submitted') and selected and not ctx['period_error']:
        ctx['report'] = report.build(request.user, ctx['period'], selected)
    elif request.GET.get('submitted') and not selected:
        messages.error(request, gettext('Choose at least one section.'))
    return render(request, 'analytics/report.html', ctx)


@login_required
def report_pdf(request):
    from . import pdf
    period, error = get_period(request)
    try:
        sections = report.parse_sections(request.GET)
        if error:
            raise report.ReportError(error)
        proverit_pravo_eksporta(request)
        check_export_limit(_account(request))
        data = report.build(request.user, period, sections)
        content = pdf.render(data)
    except (report.ReportError, ExportLimited, EksportZapreshen, pdf.FontUnavailable) as exc:
        return HttpResponse(str(exc), status=429 if isinstance(exc, ExportLimited) else
                            403 if isinstance(exc, EksportZapreshen) else 400,
                            content_type='text/plain; charset=utf-8')
    log_action(AuditLog.Action.REPORT_EXPORT, request=request, user=request.user, format='pdf', sections=sections,
               days=period.days)
    return download(content, 'application/pdf', report.filename(request.user, period, 'pdf'))


@login_required
def export_csv(request, dataset):
    if dataset not in csv_export.EXPORTS:
        raise Http404
    period, error = get_period(request)
    if error:
        return HttpResponse(error, status=400, content_type='text/plain; charset=utf-8')
    try:
        proverit_pravo_eksporta(request)
        check_export_limit(_account(request))
    except EksportZapreshen as exc:
        return HttpResponse(str(exc), status=403, content_type='text/plain; charset=utf-8')
    except ExportLimited as exc:
        return HttpResponse(str(exc), status=429, content_type='text/plain; charset=utf-8')
    content, rows = csv_export.EXPORTS[dataset](request.user, period)
    log_action(AuditLog.Action.REPORT_EXPORT, request=request, user=request.user, format='csv', dataset=dataset,
               rows=rows, days=period.days)
    return download(content, 'text/csv; charset=utf-8', report.filename(request.user, period, 'csv').replace(
        'report', dataset))
