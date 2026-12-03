from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext
from rest_framework import serializers

from . import rekomendacii as rek
from . import servisy
from .models import PlanSna, ZapisSna


class SerializatorZapisiSna(serializers.ModelSerializer):
    class Meta:
        model = ZapisSna
        fields = ('id', 'sleep_type', 'sleep_start', 'woke_at', 'awake_minutes', 'duration_minutes', 'local_date',
                  'quality', 'awakenings', 'notes', 'created_at', 'updated_at')
        read_only_fields = ('id', 'duration_minutes', 'local_date', 'created_at', 'updated_at')

    def validate(self, attrs):
        inst = self.instance
        start = attrs.get('sleep_start', inst.sleep_start if inst else None)
        woke = attrs.get('woke_at', inst.woke_at if inst else None)
        awake = attrs.get('awake_minutes', inst.awake_minutes if inst else 0) or 0
        errors = servisy.proverit_zapis(self.context['request'].user, start, woke, awake,
                                          exclude_pk=inst.pk if inst else None)
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def _save(self, record):
        try:
            return servisy.sohranit_zapis(self.context['request'].user, record, zapros=self.context['request'])
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)

    def create(self, validated_data):
        return self._save(ZapisSna(**validated_data))

    def update(self, instance, validated_data):
        for k, v in validated_data.items():
            setattr(instance, k, v)
        return self._save(instance)


class SerializatorPlanaSna(serializers.ModelSerializer):
    class Meta:
        model = PlanSna
        fields = ('activity_level', 'work_schedule', 'wake_time', 'target_minutes', 'usual_minutes',
                  'fall_asleep_minutes', 'remind_prepare', 'prepare_lead_minutes', 'remind_bedtime', 'remind_wake',
                  'remind_record', 'remind_weekly', 'updated_at')
        read_only_fields = ('updated_at',)

    def validate(self, attrs):
        profile = self.context['request'].user
        rec = rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(profile))
        target = attrs.get('target_minutes')
        if target is not None:
            if rec is None:
                raise serializers.ValidationError({'target_minutes': gettext('Add a date of birth before choosing a target.')})
            if not int(rec.plan_min * 60) <= target <= int(rec.plan_max * 60):
                raise serializers.ValidationError({'target_minutes': gettext(
                    'Choose a target between %(a)s and %(b)s minutes.') % {'a': int(rec.plan_min * 60),
                                                                          'b': int(rec.plan_max * 60)}})
        merged = {f: attrs.get(f, getattr(self.instance, f, None)) for f in
                  ('wake_time', 'remind_prepare', 'remind_bedtime', 'remind_wake', 'remind_record')}
        if any(merged[k] for k in ('remind_prepare', 'remind_bedtime', 'remind_wake', 'remind_record')) \
                and not merged['wake_time']:
            raise serializers.ValidationError({'wake_time': gettext('Set a wake-up time to use bedtime and wake-up reminders.')})
        return attrs


def dannye_rekomendacii(profile, now=None):
    s = servisy.svodka(profile, now)
    rec, sched, age = s['rec'], s['schedule'], s['age']
    return {
        'profile': {'is_family_profile': profile.is_family_profile, 'timezone': profile.timezone,
                    'birth_date_set': profile.birth_date is not None},
        'age': {'years': age.years, 'months': age.months, 'label': str(age.label())} if age else None,
        'recommendation': {
            'category': rec.category, 'label': str(rec.label), 'min_hours': rec.min_hours, 'max_hours': rec.max_hours,
            'planning_range_hours': [rec.plan_min, rec.plan_max], 'includes_naps': rec.includes_naps,
            'schedule_supported': rec.schedule_supported, 'sources': [rek.ISTOCHNIKI[k] for k in rec.sources],
            'notes': [str(n) for n in rec.notes], 'guideline_version': rek.VERSIYA_REKOMENDACIY,
        } if rec else None,
        'target_minutes': s['target_minutes'], 'target_is_medical_requirement': False,
        'schedule': {
            'wake': sched.wake.isoformat(), 'bedtime': sched.bedtime.isoformat(), 'sleep_onset': sched.onset.isoformat(),
            'onset_range': [sched.onset_earliest.isoformat() if sched.onset_earliest else None,
                            sched.onset_latest.isoformat()], 'daytime_sleep': sched.daytime,
        } if sched else None,
        'needs': {'birth_date': s['needs_birth_date'], 'wake_time': s['needs_wake_time']},
        'last_recorded_day': {'date': s['last'].local_date.isoformat(), 'recorded_minutes': s['last_day_total'],
                              'status': s['last_status'], 'difference_minutes': s['last_diff'],
                              'progress_pct_of_target': s['progress']} if s['last'] else None,
        'guidance': [t['text'] for t in servisy.sovety(profile, s['plan'], rec)],
        'disclaimer': str(servisy.PREDUPREZHDENIE),
    }
