"""Medications and inventory API. Every queryset is limited to request.user."""

from django.shortcuts import get_object_or_404
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.reminders import services as reminder_services

from . import services
from .models import Medication
from .serializers import InventoryAdjustmentSerializer, MedicationSerializer, StockChangeSerializer
from django.utils.translation import gettext


class MedicationViewSet(viewsets.ModelViewSet):
    """/api/v1/medications/ — filter ``status``. PATCH ``status`` to pause,
    resume or complete. Stock is changed through /api/v1/inventory/."""

    serializer_class = MedicationSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = Medication.objects.filter(user=self.request.user).prefetch_related('schedules')
        wanted = self.request.query_params.get('status')
        if self.action == 'list' and wanted:
            if wanted not in Medication.Status.values:
                raise ValidationError({'status': gettext('Use active, paused or completed.')})
            qs = qs.filter(status=wanted)
        return qs

    def perform_create(self, serializer):
        data = dict(serializer.validated_data)
        item = data.pop('source_item', None)
        confirmed = data.pop('confirm_details', False)
        data.pop('status', None)
        serializer.instance = services.create_medication(
            self.request.user, data, source_item=item, details_confirmed=confirmed,
            request=self.request)

    def perform_update(self, serializer):
        data = dict(serializer.validated_data)
        data.pop('confirm_details', None)
        new_status = data.pop('status', None)
        services.update_medication(serializer.instance, data, request=self.request)
        if new_status:
            services.set_status(serializer.instance, new_status, request=self.request)
        reminder_services.ensure_doses(self.request.user)

    def perform_destroy(self, instance):
        services.delete_medication(instance, request=self.request)


class InventoryViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """/api/v1/inventory/ — GET stock of all medicines; POST a change
    (``refill``, ``set`` or ``stop_tracking``); GET /{medication_id}/ for its log."""

    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Medication.objects.filter(user=self.request.user)

    def list(self, request):
        rows = [{
            'medication': m.pk, 'name': m.display_name, 'status': m.status, 'unit': m.unit,
            'stock_quantity': float(m.stock_quantity) if m.stock_quantity is not None else None,
            'low_stock_threshold': float(m.low_stock_threshold) if m.low_stock_threshold is not None else None,
            'is_low_stock': m.is_low_stock,
        } for m in self.get_queryset()]
        return Response(rows)

    def retrieve(self, request, pk=None):
        medication = get_object_or_404(self.get_queryset(), pk=pk)
        return Response({
            'medication': medication.pk,
            'stock_quantity': float(medication.stock_quantity) if medication.tracks_stock else None,
            'adjustments': InventoryAdjustmentSerializer(medication.adjustments.all()[:100], many=True).data,
        })

    def create(self, request):
        payload = StockChangeSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        medication = get_object_or_404(self.get_queryset(), pk=data['medication'])
        if data['action'] == 'refill':
            medication = services.add_stock(medication, data['quantity'], note=data['note'], request=request)
        elif data['action'] == 'set':
            medication = services.set_stock(medication, data['quantity'], note=data['note'], request=request)
        else:
            medication = services.set_stock(medication, None, request=request)
        reminder_services._check_low_stock(medication)
        return Response(MedicationSerializer(medication, context={'request': request}).data,
                        status=status.HTTP_200_OK)
