from decimal import Decimal

from rest_framework import serializers

from apps.prescriptions.models import Prescription, PrescriptionItem

from .models import InventoryAdjustment, Medication
from django.utils.translation import gettext


class ScheduleBriefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    time_of_day = serializers.TimeField(format='%H:%M')
    dose_amount = serializers.DecimalField(max_digits=7, decimal_places=2, coerce_to_string=False)
    weekdays = serializers.ListField(source='weekday_list', child=serializers.IntegerField())
    note = serializers.CharField()


class MedicationSerializer(serializers.ModelSerializer):
    stock_quantity = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=Decimal('0'),
                                              max_value=Decimal('100000'), required=False,
                                              allow_null=True, coerce_to_string=False)
    low_stock_threshold = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=Decimal('0'),
                                                   max_value=Decimal('100000'), required=False,
                                                   allow_null=True, coerce_to_string=False)
    source_item = serializers.PrimaryKeyRelatedField(queryset=PrescriptionItem.objects.none(),
                                                     required=False, allow_null=True)
    confirm_details = serializers.BooleanField(write_only=True, required=False, default=False)
    schedules = ScheduleBriefSerializer(many=True, read_only=True)
    is_low_stock = serializers.BooleanField(read_only=True)

    class Meta:
        model = Medication
        fields = ('id', 'name', 'strength', 'form', 'unit', 'instructions', 'notes', 'start_date',
                  'end_date', 'status', 'source', 'source_item', 'confirm_details',
                  'details_confirmed_at', 'stock_quantity', 'low_stock_threshold', 'is_low_stock',
                  'schedules', 'completed_at', 'created_at', 'updated_at')
        read_only_fields = ('source', 'details_confirmed_at', 'completed_at', 'created_at', 'updated_at')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        if request is not None and request.user.is_authenticated:
            # Only items of the user's own confirmed prescriptions that they checked.
            self.fields['source_item'].queryset = PrescriptionItem.objects.filter(
                prescription__user=request.user, prescription__status=Prescription.Status.CONFIRMED,
                verified=True)
        if self.instance is not None and not isinstance(self.instance, list):
            self.fields['stock_quantity'].read_only = True   # change via /inventory/
            self.fields['source_item'].read_only = True

    def validate(self, attrs):
        start = attrs.get('start_date', getattr(self.instance, 'start_date', None))
        end = attrs.get('end_date', getattr(self.instance, 'end_date', None))
        if start and end and end < start:
            raise serializers.ValidationError({'end_date': gettext('The end date cannot be before the start date.')})
        if self.instance is None and attrs.get('source_item') and not attrs.get('confirm_details'):
            raise serializers.ValidationError({'confirm_details': gettext('Confirm that the details match your '
                                                                  'confirmed prescription.')})
        return attrs


class InventoryAdjustmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = InventoryAdjustment
        fields = ('id', 'change', 'quantity_after', 'reason', 'dose', 'note', 'created_at')


class StockChangeSerializer(serializers.Serializer):
    medication = serializers.IntegerField()
    action = serializers.ChoiceField(choices=['refill', 'set', 'stop_tracking'])
    quantity = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=Decimal('0'),
                                        max_value=Decimal('100000'), required=False)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')

    def validate(self, attrs):
        if attrs['action'] != 'stop_tracking' and attrs.get('quantity') is None:
            raise serializers.ValidationError({'quantity': gettext('This field is required.')})
        if attrs['action'] == 'refill' and attrs['quantity'] <= 0:
            raise serializers.ValidationError({'quantity': gettext('Enter an amount greater than zero.')})
        return attrs
