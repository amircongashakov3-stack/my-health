from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from . import services
from .models import HealthProfile, Measurement, MeasurementRevision
from .validators import validate_measurement
from django.utils.translation import gettext


class HealthProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = HealthProfile
        fields = ('sex', 'blood_type', 'blood_type_confirmed', 'allergies',
                  'chronic_conditions', 'notes', 'updated_at')
        read_only_fields = ('updated_at',)

    def validate(self, attrs):
        blood_type = attrs.get('blood_type', getattr(self.instance, 'blood_type', ''))
        confirmed = attrs.get('blood_type_confirmed',
                              getattr(self.instance, 'blood_type_confirmed', False))
        if confirmed and not blood_type:
            raise serializers.ValidationError(
                {'blood_type_confirmed': gettext('Choose a blood type before marking it confirmed.')})
        return attrs


class MeasurementSerializer(serializers.ModelSerializer):
    value = serializers.DecimalField(max_digits=7, decimal_places=2, coerce_to_string=False)
    value2 = serializers.DecimalField(max_digits=7, decimal_places=2, coerce_to_string=False,
                                      required=False, allow_null=True)
    kind_label = serializers.CharField(source='get_kind_display', read_only=True)
    display_value = serializers.CharField(read_only=True)

    class Meta:
        model = Measurement
        fields = ('id', 'kind', 'kind_label', 'value', 'value2', 'unit', 'display_value',
                  'activity_type', 'measured_at', 'comment', 'created_at', 'updated_at')
        read_only_fields = ('id', 'unit', 'created_at', 'updated_at')

    def validate(self, attrs):
        instance = self.instance
        if instance is not None and 'kind' in attrs and attrs['kind'] != instance.kind:
            raise serializers.ValidationError(
                {'kind': gettext('The type of an existing measurement cannot be changed.')})
        kind = attrs.get('kind', getattr(instance, 'kind', None))
        if kind is None:
            raise serializers.ValidationError({'kind': gettext('This field is required.')})

        def current(name):
            return attrs[name] if name in attrs else getattr(instance, name, None)

        try:
            validate_measurement(kind, current('value'), current('value2'), current('measured_at'))
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict)
        return attrs

    def create(self, validated_data):
        request = self.context['request']
        return services.create_measurement(request.user, request=request, **validated_data)

    def update(self, instance, validated_data):
        validated_data.pop('kind', None)
        measurement, _ = services.update_measurement(
            instance, request=self.context['request'], **validated_data)
        return measurement


class MeasurementRevisionSerializer(serializers.ModelSerializer):
    measurement = serializers.IntegerField(source='measurement_ref', read_only=True)
    exists = serializers.SerializerMethodField()

    class Meta:
        model = MeasurementRevision
        fields = ('id', 'measurement', 'exists', 'action', 'snapshot', 'changed_fields',
                  'created_at')

    def get_exists(self, obj):
        return obj.measurement_id is not None
