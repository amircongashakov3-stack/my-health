"""Personal Health API. Every queryset is limited to request.user, so other
users' records are indistinguishable from records that do not exist (404)."""

import datetime

from django.utils.dateparse import parse_date
from django.utils import timezone
from rest_framework import generics, mixins, permissions, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import services
from .models import Measurement, MeasurementRevision
from .serializers import HealthProfileSerializer, MeasurementRevisionSerializer, \
    MeasurementSerializer
from django.utils.translation import gettext


class HealthProfileAPIView(generics.RetrieveUpdateAPIView):
    """GET / PATCH /api/v1/health/profile/"""

    serializer_class = HealthProfileSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_object(self):
        return services.get_health_profile(self.request.user)

    def perform_update(self, serializer):
        changed = sorted(serializer.validated_data.keys())
        serializer.save()
        if changed:
            log_action(AuditLog.Action.HEALTH_PROFILE_UPDATE, request=self.request,
                       fields=changed, source='api')


def _date_param(request, name):
    raw = request.query_params.get(name)
    if not raw:
        return None
    value = parse_date(raw)
    if value is None:
        raise ValidationError({name: gettext('Use the format YYYY-MM-DD.')})
    return value


class MeasurementViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                         mixins.RetrieveModelMixin, mixins.UpdateModelMixin,
                         mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """/api/v1/health/measurements/

    Filters: ``kind``, ``period`` (7, 30, 90, all), ``from`` and ``to``
    (YYYY-MM-DD, in the user's time zone).
    """

    serializer_class = MeasurementSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = Measurement.objects.filter(user=self.request.user)
        if self.action != 'list':
            return qs
        params = self.request.query_params
        kind = params.get('kind')
        if kind:
            if kind not in Measurement.Kind.values:
                raise ValidationError({'kind': gettext('Unknown kind. Use one of: {join}.').format(join=", ".join(Measurement.Kind.values))})
            qs = qs.filter(kind=kind)
        period = params.get('period')
        if period:
            if period not in services.PERIODS:
                raise ValidationError({'period': gettext('Use 7, 30, 90 or all.')})
            qs = services.filter_period(qs, period)
        tz = timezone.get_current_timezone()
        start, end = _date_param(self.request, 'from'), _date_param(self.request, 'to')
        if start:
            qs = qs.filter(measured_at__gte=datetime.datetime.combine(start, datetime.time.min, tz))
        if end:
            qs = qs.filter(measured_at__lt=datetime.datetime.combine(
                end + datetime.timedelta(days=1), datetime.time.min, tz))
        return qs

    def perform_destroy(self, instance):
        services.delete_measurement(instance, request=self.request)

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        measurement = self.get_object()  # 404 unless it belongs to the user
        revisions = services.history_for(request.user, measurement.pk)
        return Response(MeasurementRevisionSerializer(revisions, many=True).data)


class MeasurementHistoryAPIView(generics.ListAPIView):
    """GET /api/v1/health/history/?measurement=<id> — all changes, including
    deleted measurements."""

    serializer_class = MeasurementRevisionSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = MeasurementRevision.objects.filter(user=self.request.user)
        ref = self.request.query_params.get('measurement')
        if ref:
            if not ref.isdigit():
                raise ValidationError({'measurement': gettext('Must be a measurement id.')})
            qs = qs.filter(measurement_ref=int(ref))
        return qs


class HealthStatsAPIView(APIView):
    """GET /api/v1/health/stats/?period=30 — latest values, descriptive
    statistics and chart series for the signed-in user."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = request.query_params.get('period', services.DEFAULT_PERIOD)
        if period not in services.PERIODS:
            raise ValidationError({'period': gettext('Use 7, 30, 90 or all.')})
        return Response(services.dashboard_payload(request.user, period))
