from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.medicines.models import Medication

from .models import DoseEvent, Notification, Schedule
from django.utils.translation import gettext


class ScheduleSerializer(serializers.ModelSerializer):
    medication = serializers.PrimaryKeyRelatedField(queryset=Medication.objects.none())
    time_of_day = serializers.TimeField(format='%H:%M')
    dose_amount = serializers.DecimalField(max_digits=7, decimal_places=2, min_value=Decimal('0.01'),
                                           max_value=Decimal('100'), coerce_to_string=False)
    weekdays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6),
                                     source='weekday_list', required=False)
    confirm_schedule = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = Schedule
        fields = ('id', 'medication', 'time_of_day', 'dose_amount', 'weekdays', 'note',
                  'confirm_schedule', 'confirmed_at', 'created_at')
        read_only_fields = ('confirmed_at', 'created_at')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        if request is not None and request.user.is_authenticated:
            self.fields['medication'].queryset = Medication.objects.filter(user=request.user)
        if self.instance is not None and not isinstance(self.instance, list):
            self.fields['medication'].read_only = True

    def validate(self, attrs):
        medication = attrs.get('medication') or getattr(self.instance, 'medication', None)
        days = attrs.get('weekday_list')
        if days is not None and not days:
            raise serializers.ValidationError({'weekdays': gettext('Choose at least one day.')})
        time = attrs.get('time_of_day')
        if medication is not None and time is not None:
            clash = medication.schedules.filter(time_of_day=time)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError({'time_of_day': gettext('This medicine already has a dose at this time.')})
        if medication is not None and medication.source == Medication.Source.PRESCRIPTION \
                and not attrs.get('confirm_schedule'):
            raise serializers.ValidationError({'confirm_schedule': gettext('Confirm that this time and dose match '
                                                                   'what your doctor prescribed.')})
        return attrs

    def _apply(self, instance, attrs):
        days = attrs.pop('weekday_list', None)
        confirm = attrs.pop('confirm_schedule', False)
        for key, value in attrs.items():
            setattr(instance, key, value)
        if days is not None:
            instance.weekdays = sum(1 << d for d in set(days))
        if confirm:
            instance.confirmed_at = timezone.now()
        instance.save()
        return instance

    def create(self, validated_data):
        return self._apply(Schedule(), validated_data)

    def update(self, instance, validated_data):
        return self._apply(instance, validated_data)


class DoseSerializer(serializers.ModelSerializer):
    medication_name = serializers.CharField(source='medication.display_name', read_only=True)
    unit = serializers.CharField(source='medication.unit', read_only=True)
    dose_amount = serializers.DecimalField(max_digits=7, decimal_places=2, coerce_to_string=False)
    state = serializers.SerializerMethodField()
    due_at = serializers.DateTimeField(read_only=True)
    recorded_by = serializers.SerializerMethodField()

    class Meta:
        model = DoseEvent
        fields = ('id', 'medication', 'medication_name', 'schedule', 'local_date', 'scheduled_for',
                  'due_at', 'dose_amount', 'unit', 'status', 'state', 'recorded_at', 'recorded_by',
                  'snoozed_until', 'snooze_count')
        read_only_fields = fields

    def get_state(self, obj):
        return obj.state()

    def get_recorded_by(self, obj):
        """Who recorded taken/skipped: 'self', or the caregiver's name (Stage 9)."""
        if not obj.recorded_by_id:
            return None
        if obj.recorded_by_id == obj.user_id:
            return {'self': True, 'name': None}
        return {'self': False, 'name': obj.recorded_by.display_name}


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ('id', 'kind', 'title', 'body', 'url', 'medication', 'dose', 'created_at', 'read_at',
                  'browser_shown_at')
        read_only_fields = fields
