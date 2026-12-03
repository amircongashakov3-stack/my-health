"""Health Analytics API (``/api/v1/analytics/``, namespace ``analytics_api`` —
MEDICAL: send ``X-Profile-Id`` for a family member). Read-only (GET); PUT is
not allowed. Query: ``period=7d|30d|90d|6m|12m|custom`` (+ ``start``/``end``)."""

from rest_framework import permissions, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import csv_export, period as periods, report, services
from backend_2.permissions import EksportZapreshen, proverit_pravo_eksporta

from .views import ExportLimited, check_export_limit, download
from django.utils.translation import gettext


def _account(request):
    account = getattr(request._request, 'account', None)
    return account if account is not None and getattr(account, 'is_authenticated', False) else request.user


def _period(request):
    try:
        return periods.parse(request.query_params, request.user)
    except periods.PeriodError as exc:
        raise ValidationError({'period': str(exc)})


def _jsonable(value):
    import json
    return json.loads(json.dumps(value, default=str))


class AnalyticsViewSet(viewsets.ViewSet):
    """overview/ · blood-pressure/ · medications/?by=day|week|month · labs/?analyte= · prescriptions/ ·
    appointments/ · report/preview/?sections=a,b · report/pdf/ · export/blood-pressure|intake|labs/"""

    permission_classes = [permissions.IsAuthenticated]

    def _respond(self, request, data):
        return Response(_jsonable({'period': _period(request).as_dict(), **data}))

    @action(detail=False, methods=['get'])
    def overview(self, request):
        return Response(_jsonable(services.overview(request.user, _period(request))))

    @action(detail=False, methods=['get'], url_path='blood-pressure')
    def blood_pressure(self, request):
        return self._respond(request, services.blood_pressure(request.user, _period(request)))

    @action(detail=False, methods=['get'])
    def medications(self, request):
        by = request.query_params.get('by', 'day')
        if by not in ('day', 'week', 'month'):
            raise ValidationError({'by': gettext('Use day, week or month.')})
        return self._respond(request, services.medications(request.user, _period(request), buckets=by))

    @action(detail=False, methods=['get'])
    def labs(self, request):
        analyte = request.query_params.get('analyte')
        if analyte is not None and not analyte.isdigit():
            raise ValidationError({'analyte': gettext('Must be an id.')})
        try:
            return self._respond(request, services.labs(request.user, _period(request), int(analyte) if analyte else None))
        except LookupError:
            raise NotFound()

    @action(detail=False, methods=['get'])
    def prescriptions(self, request):
        return self._respond(request, services.prescriptions(request.user, _period(request)))

    @action(detail=False, methods=['get'])
    def appointments(self, request):
        return self._respond(request, services.appointments(request.user, _period(request)))

    def _report(self, request):
        try:
            sections = report.parse_sections(request.query_params)
            return report.build(request.user, _period(request), sections)
        except report.ReportError as exc:
            raise ValidationError({'sections': str(exc)})

    @action(detail=False, methods=['get'], url_path='report/preview')
    def report_preview(self, request):
        data = self._report(request)
        data['period'] = data['period'].as_dict()
        data.pop('section_labels', None)
        data['lab_rows'] = [{'collected_on': r.report.date, 'test': r.name, 'result': r.value_text, 'unit': r.unit,
                             'lab_reference_range': r.range_text or None, 'compared': r.flag}
                            for r in data.get('lab_rows', [])]
        return Response(_jsonable(data))

    @action(detail=False, methods=['get'], url_path='report/pdf')
    def report_pdf(self, request):
        from . import pdf
        try:
            proverit_pravo_eksporta(request._request)
            check_export_limit(_account(request))
        except EksportZapreshen as exc:
            return Response({'detail': str(exc), 'code': 'export_not_allowed'}, status=403)
        except ExportLimited as exc:
            return Response({'detail': str(exc)}, status=429)
        data = self._report(request)
        try:
            content = pdf.render(data)
        except pdf.FontUnavailable as exc:
            return Response({'detail': str(exc)}, status=503)
        log_action(AuditLog.Action.REPORT_EXPORT, request=request._request, user=request.user, format='pdf',
                   sections=data['sections'], days=data['period'].days)
        return download(content, 'application/pdf', report.filename(request.user, data['period'], 'pdf'))

    @action(detail=False, methods=['get'], url_path=r'export/(?P<dataset>[a-z-]+)')
    def export(self, request, dataset=None):
        if dataset not in csv_export.EXPORTS:
            raise NotFound()
        period = _period(request)
        try:
            proverit_pravo_eksporta(request._request)
            check_export_limit(_account(request))
        except EksportZapreshen as exc:
            return Response({'detail': str(exc), 'code': 'export_not_allowed'}, status=403)
        except ExportLimited as exc:
            return Response({'detail': str(exc)}, status=429)
        content, rows = csv_export.EXPORTS[dataset](request.user, period)
        log_action(AuditLog.Action.REPORT_EXPORT, request=request._request, user=request.user, format='csv',
                   dataset=dataset, rows=rows, days=period.days)
        return download(content, 'text/csv; charset=utf-8', f'my-health-{dataset}-{period.start:%Y%m%d}-{period.end:%Y%m%d}.csv')
