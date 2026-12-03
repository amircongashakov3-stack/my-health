"""Prescriptions API. Every queryset is limited to request.user."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from . import services, views
from .models import Prescription
from .serializers import PrescriptionSerializer, ScanRequestSerializer
from .validators import check_upload
from django.utils.translation import gettext


class PrescriptionViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                          mixins.RetrieveModelMixin, mixins.UpdateModelMixin,
                          mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """/api/v1/prescriptions/ — list (filter ``status``), create manually,
    retrieve, PATCH (any edit returns it to draft), delete.

    Extra actions: ``scanner`` (capabilities), ``scan`` (upload + recognise),
    ``{id}/confirm``, ``{id}/document``.
    """

    serializer_class = PrescriptionSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = (Prescription.objects.filter(user=self.request.user)
              .select_related('document').prefetch_related('items'))
        wanted = self.request.query_params.get('status')
        if self.action == 'list' and wanted:
            if wanted not in Prescription.Status.values:
                raise ValidationError({'status': gettext('Use draft or confirmed.')})
            qs = qs.filter(status=wanted)
        return qs

    def perform_destroy(self, instance):
        services.delete_prescription(instance, request=self.request)

    @action(detail=False, methods=['get'])
    def scanner(self, request):
        from django.conf import settings
        return Response({
            **services.scanner_status(),
            'accepted_types': ['image/jpeg', 'image/png', 'image/webp', 'application/pdf'],
            'max_size_mb': settings.MAX_UPLOAD_SIZE_MB,
            'max_pdf_pages': settings.PRESCRIPTION_MAX_PAGES,
            'methods': list(services.METHODS),
        })

    @action(detail=False, methods=['post'], parser_classes=[MultiPartParser, FormParser])
    def scan(self, request):
        payload = ScanRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        method = payload.validated_data['method']
        consent = payload.validated_data['ai_consent']
        scanner = services.scanner_status()
        if method == services.METHOD_AI:
            if not scanner['ai']['available']:
                raise ValidationError({'method': gettext('AI recognition is not connected on this server.')})
            if not consent:
                raise ValidationError({'ai_consent': gettext('Explicit consent is required to send this '
                                                     'document to the AI service.')})
        try:
            checked = check_upload(payload.validated_data['document'])
        except DjangoValidationError as exc:
            raise ValidationError({'document': exc.messages})
        if method == services.METHOD_LOCAL:
            problem = services.local_method_problem(checked, scanner)
            if problem:
                raise ValidationError({'method': problem})
        prescription = services.create_from_upload(request.user, checked, method,
                                                   ai_consent=consent, request=request)
        data = self.get_serializer(prescription).data
        return Response(data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        prescription = self.get_object()
        problems = services.confirm(prescription, request=request)
        if problems:
            return Response({'detail': gettext('The prescription cannot be confirmed yet.'),
                             'problems': problems}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(prescription).data)

    @action(detail=True, methods=['get', 'delete'])
    def document(self, request, pk=None):
        prescription = self.get_object()  # 404 unless owned by the user
        if request.method == 'DELETE':
            if not services.delete_document(prescription, request=request):
                return Response({'detail': gettext('This prescription has no document.')},
                                status=status.HTTP_404_NOT_FOUND)
            return Response(status=status.HTTP_204_NO_CONTENT)
        return views.serve_document(prescription, request.query_params.get('download') == '1')
