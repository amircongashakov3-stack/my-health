"""Lab reports API. Every queryset is limited to request.user (others → 404).
Trends, series and comparisons use CONFIRMED results only."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Q
from django.utils.dateparse import parse_date
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ai_assistant.services import lab_ai
from apps.prescriptions.validators import check_upload
from apps.prescriptions.views import _private_headers

from . import services
from .models import LabAnalyte, LabAnalyteMerge, LabReport
from .serializers import (AnalyteSerializer, LabReportSerializer, LabResultSerializer, ScanSerializer,
                          VersionSerializer, explanation_data)
from django.utils.translation import gettext


class LabReportViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin,
                       mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """/api/v1/lab-reports/ (+ scanner/, scan/, compare/, {id}/confirm/, {id}/document/, {id}/explanation/)"""

    serializer_class = LabReportSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = (LabReport.objects.filter(user=self.request.user)
              .select_related('document').prefetch_related('results'))
        wanted = self.request.query_params.get('status')
        if self.action == 'list' and wanted:
            if wanted not in LabReport.Status.values:
                raise ValidationError({'status': gettext('Use draft or confirmed.')})
            qs = qs.filter(status=wanted)
        return qs

    def perform_destroy(self, instance):
        services.delete_report(instance, request=self.request)

    @action(detail=False, methods=['get'])
    def scanner(self, request):
        from django.conf import settings
        return Response({**services.scanner_status(),
                         'accepted_types': ['image/jpeg', 'image/png', 'image/webp', 'application/pdf'],
                         'max_size_mb': settings.MAX_UPLOAD_SIZE_MB,
                         'max_pdf_pages': settings.PRESCRIPTION_MAX_PAGES,
                         'methods': list(services.METHODS)})

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def scan(self, request):
        payload = ScanSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        method, consent = payload.validated_data['method'], payload.validated_data['ai_consent']
        scanner = services.scanner_status()
        if method == services.METHOD_AI:
            if not scanner['ai']['available']:
                raise ValidationError({'method': gettext('AI recognition is not connected on this server.')})
            if not consent:
                raise ValidationError({'ai_consent': gettext('Explicit consent is required to send this document '
                                                     'to the AI service.')})
        try:
            checked = check_upload(payload.validated_data['document'])
        except DjangoValidationError as exc:
            raise ValidationError({'document': exc.messages})
        if method == services.METHOD_LOCAL:
            problem = services.local_method_problem(checked, scanner)
            if problem:
                raise ValidationError({'method': problem})
        report = services.create_from_upload(request.user, checked, method, ai_consent=consent, request=request)
        return Response(self.get_serializer(report).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        report = self.get_object()
        problems = services.confirm(report, request=request)
        if problems:
            return Response({'detail': gettext('The report cannot be confirmed yet.'), 'problems': problems},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(report).data)

    @action(detail=True, methods=['get', 'delete'])
    def document(self, request, pk=None):
        from django.http import FileResponse, Http404
        report = self.get_object()
        if request.method == 'DELETE':
            if not services.delete_document(report, request=request):
                return Response({'detail': gettext('This report has no document.')}, status=status.HTTP_404_NOT_FOUND)
            return Response(status=status.HTTP_204_NO_CONTENT)
        document = report.document
        if document is None or not document.file:
            raise Http404
        response = FileResponse(document.file.open('rb'), content_type=document.content_type,
                                as_attachment=request.query_params.get('download') == '1',
                                filename=f'lab-report-{report.pk}.{document.extension}')
        return _private_headers(response)

    @action(detail=True, methods=['get', 'post'])
    def explanation(self, request, pk=None):
        report = self.get_object()
        if request.method == 'GET':
            return Response({'explanation': explanation_data(report), 'ai': lab_ai.status()})
        consent = request.data.get('ai_consent') in (True, 'true', '1', 'on')
        try:
            explanation = services.explain(report, consent=consent, request=request)
        except lab_ai.AIConsentRequired as exc:
            raise ValidationError({'ai_consent': str(exc)})
        except ValueError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response(explanation_data(report, explanation), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='explanation/match')
    def explanation_match(self, request, pk=None):
        """{"result_id": id, "accept": true|false} — confirm or reject an AI suggestion."""
        report = self.get_object()
        rid, accept = request.data.get('result_id'), request.data.get('accept')
        if not isinstance(rid, int) or not isinstance(accept, bool):
            raise ValidationError({'detail': gettext('Give "result_id" (number) and "accept" (true or false).')})
        try:
            services.decide_match(request.user, report, rid, accept, request=request)
        except ValueError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response(explanation_data(report))

    @action(detail=True, methods=['get'])
    def versions(self, request, pk=None):
        """Confirmations and edits after confirmation, with old and new values."""
        report = self.get_object()
        return Response(VersionSerializer(report.versions.all(), many=True).data)

    @action(detail=False, methods=['get'])
    def compare(self, request):
        ids = [request.query_params.get('a', ''), request.query_params.get('b', '')]
        if not all(i.isdigit() for i in ids) or ids[0] == ids[1]:
            raise ValidationError({'detail': gettext('Give two different report ids as ?a=…&b=….')})
        reports = {str(r.pk): r for r in LabReport.objects.filter(
            user=request.user, status=LabReport.Status.CONFIRMED, pk__in=ids)}
        if len(reports) != 2:
            raise NotFound(gettext('Both reports must be your own confirmed reports.'))
        rows = services.compare_reports(request.user, reports[ids[0]], reports[ids[1]])
        return Response({'a': int(ids[0]), 'b': int(ids[1]), 'rows': [{
            'analyte': {'id': r['analyte'].pk, 'name': r['analyte'].name, 'unit': r['analyte'].unit},
            'a': LabResultSerializer(r['first']).data if r['first'] else None,
            'b': LabResultSerializer(r['second']).data if r['second'] else None,
            'change': float(r['change']) if r['change'] is not None else None,
            'range_differs': r['range_differs'],
        } for r in rows]})


class LabResultListView(APIView):
    """/api/v1/lab-results/?analyte=&from=&to= — confirmed results only."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        qs = services.confirmed_results(request.user).order_by('-report__collected_on', 'position')
        analyte = request.query_params.get('analyte')
        if analyte:
            if not analyte.isdigit():
                raise ValidationError({'analyte': gettext('Must be an id.')})
            qs = qs.filter(analyte_id=int(analyte))
        for name, lookup in (('from', 'report__collected_on__gte'), ('to', 'report__collected_on__lte')):
            if request.query_params.get(name):
                day = parse_date(request.query_params[name])
                if day is None:
                    raise ValidationError({name: gettext('Use the format YYYY-MM-DD.')})
                qs = qs.filter(**{lookup: day})
        return Response([{**LabResultSerializer(r).data, 'report': r.report_id,
                          'collected_on': r.report.collected_on} for r in qs[:1000]])


class AnalyteViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """/api/v1/analytes/, /{id}/series/, /{id}/merge/ {"target": id, "confirm": true},
    /{id}/merges/ (active combinations), /{id}/merges/{merge_id}/undo/"""

    serializer_class = AnalyteSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return (LabAnalyte.objects.filter(user=self.request.user)
                .annotate(confirmed_count=Count('results', filter=Q(results__verified=True,
                                                                   results__report__status='confirmed')))
                .filter(confirmed_count__gt=0))

    @action(detail=True, methods=['get'])
    def series(self, request, pk=None):
        analyte = self.get_object()
        return Response({'analyte': AnalyteSerializer(analyte).data,
                         'note': gettext('Each point is compared with the range printed by its own laboratory. '
                                 'Values are never converted between units.'),
                         'points': services.series(request.user, analyte)})

    @action(detail=True, methods=['post'])
    def merge(self, request, pk=None):
        source = self.get_object()
        target_id = str(request.data.get('target', ''))
        if not target_id.isdigit():
            raise ValidationError({'target': gettext('Give the id of the test to combine with.')})
        target = LabAnalyte.objects.filter(user=request.user, pk=int(target_id)).first()
        if target is None:
            raise NotFound(gettext('No such test.'))
        if source.unit_key != target.unit_key:
            raise ValidationError({'target': gettext('Tests with different units cannot be combined. '
                                             'MY HEALTH does not convert units.')})
        if request.data.get('confirm') is not True:
            return Response({'detail': gettext('Confirm that these are the same laboratory test by sending '
                                       '"confirm": true.'),
                             'source': {'id': source.pk, 'name': source.name, 'unit': source.unit},
                             'target': {'id': target.pk, 'name': target.name, 'unit': target.unit}},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            merge = services.merge_analytes(request.user, source, target, request=request)
        except ValueError as exc:
            raise ValidationError({'target': str(exc)})
        return Response({'merged_into': target.pk, 'merge_id': merge.pk})

    @action(detail=True, methods=['get'])
    def merges(self, request, pk=None):
        analyte = self.get_object()
        return Response([{'id': m.pk, 'name': m.source_name, 'unit': m.source_unit, 'created_at': m.created_at}
                         for m in analyte.merged_names.filter(undone_at__isnull=True)])

    @action(detail=True, methods=['post'], url_path=r'merges/(?P<merge_id>\d+)/undo')
    def undo_merge(self, request, pk=None, merge_id=None):
        analyte = LabAnalyte.objects.filter(user=request.user, pk=pk).first()
        merge = LabAnalyteMerge.objects.filter(user=request.user, pk=merge_id, target=analyte).first() \
            if analyte else None
        if merge is None:
            raise NotFound(gettext('No such combination.'))
        try:
            restored = services.undo_merge(request.user, merge, request=request)
        except ValueError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'restored': restored.pk})


class PendingGroupingView(APIView):
    """/api/v1/lab-results/pending-grouping/ — confirmed results not yet in any
    test history, each with the tests (same unit only) it could join."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response([{**LabResultSerializer(r).data, 'report': r.report_id,
                          'options': [{'id': a.pk, 'name': a.name, 'unit': a.unit}
                                      for a in services.grouping_options(request.user, r)]}
                         for r in services.pending_grouping(request.user)[:500]])


class GroupResultView(APIView):
    """POST /api/v1/lab-results/{id}/group/ {"new": true} or {"analyte": id}
    POST /api/v1/lab-results/{id}/ungroup/"""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk, ungroup=False):
        from .models import LabResult
        result = LabResult.objects.filter(pk=pk, report__user=request.user).select_related('report').first()
        if result is None:
            raise NotFound(gettext('No such result.'))
        try:
            if ungroup:
                services.ungroup(request.user, result, request=request)
                return Response({'analyte': None})
            if request.data.get('new') is True:
                analyte = services.track_as_new(request.user, result, request=request)
            elif isinstance(request.data.get('analyte'), int):
                analyte = LabAnalyte.objects.filter(user=request.user, pk=request.data['analyte']).first()
                if analyte is None:
                    raise NotFound(gettext('No such test.'))
                services.assign_to(request.user, result, analyte, request=request)
            else:
                raise ValidationError({'detail': gettext('Send {"new": true} or {"analyte": id}.')})
        except ValueError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'analyte': analyte.pk})
