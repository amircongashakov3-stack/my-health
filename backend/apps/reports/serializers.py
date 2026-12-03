from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers

from . import services
from .models import LabAnalyte, LabReport, LabReportVersion, LabResult
from django.utils.translation import gettext


def _num(value):
    return float(value) if value is not None else None


class LabResultSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False)
    value_number = serializers.SerializerMethodField()
    range_low = serializers.SerializerMethodField()
    range_high = serializers.SerializerMethodField()
    flag_label = serializers.CharField(source='get_flag_display', read_only=True)
    number_warnings = serializers.ListField(read_only=True)

    class Meta:
        model = LabResult
        fields = ('id', 'name', 'value_text', 'unit', 'range_text', 'verified', 'ai_fields_checked',
                  'value_number', 'value_qualifier', 'range_low', 'range_high', 'flag', 'flag_label',
                  'analyte', 'was_recognised', 'source_text', 'recognition_confidence', 'recognition_issues',
                  'name_original', 'value_original', 'unit_original', 'range_original', 'ai_unverified_fields',
                  'number_warnings')
        read_only_fields = ('value_qualifier', 'flag', 'analyte', 'was_recognised', 'source_text',
                            'recognition_confidence', 'recognition_issues', 'name_original', 'value_original',
                            'unit_original', 'range_original', 'ai_unverified_fields')

    def get_value_number(self, obj):
        return _num(obj.value_number)

    def get_range_low(self, obj):
        return _num(obj.range_low)

    def get_range_high(self, obj):
        return _num(obj.range_high)


class LabReportSerializer(serializers.ModelSerializer):
    results = LabResultSerializer(many=True, required=False)
    document = serializers.SerializerMethodField()
    confirmation_problems = serializers.SerializerMethodField()
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    format_hint = serializers.SerializerMethodField()

    class Meta:
        model = LabReport
        fields = ('id', 'title', 'lab_name', 'collected_on', 'notes', 'number_format', 'format_hint',
                  'status', 'status_label', 'source',
                  'recognition_status', 'recognition_provider', 'recognition_message', 'recognised_text',
                  'ai_consent_at', 'confirmed_at', 'created_at', 'updated_at', 'document', 'results',
                  'confirmation_problems')
        read_only_fields = ('status', 'source', 'recognition_status', 'recognition_provider',
                            'recognition_message', 'recognised_text', 'ai_consent_at', 'confirmed_at',
                            'created_at', 'updated_at')

    def get_document(self, obj):
        doc = obj.document
        if doc is None:
            return None
        request = self.context.get('request')
        url = reverse('reports_api:lab-report-document', args=[obj.pk])
        return {'content_type': doc.content_type, 'pages': doc.pages, 'size': doc.size,
                'uploaded_at': doc.uploaded_at, 'url': request.build_absolute_uri(url) if request else url}

    def get_format_hint(self, obj):
        from .parser import format_hint
        return format_hint(obj.recognised_text) or None

    def get_confirmation_problems(self, obj):
        return services.confirmation_problems(obj) if obj.pk else []

    def validate_collected_on(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError(gettext('The collection date cannot be in the future.'))
        return value

    def validate_results(self, results):
        if len(results) > 200:
            raise serializers.ValidationError(gettext('At most 200 results per report.'))
        return results

    @transaction.atomic
    def create(self, validated_data):
        request = self.context['request']
        results = validated_data.pop('results', [])
        report = services.create_manual(request.user, request=request)
        for key, value in validated_data.items():
            setattr(report, key, value)
        report.save()
        self._replace(report, results)
        return report

    @transaction.atomic
    def update(self, instance, validated_data):
        before = services.snapshot(instance.pk)
        results = validated_data.pop('results', None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        instance.save()
        if results is not None:
            self._replace(instance, results)
        services.mark_edited(instance, request=self.context['request'], before=before)
        instance.refresh_from_db()
        return instance

    def _replace(self, report, rows):
        existing = {r.pk: r for r in report.results.all()}
        keep = set()
        for position, data in enumerate(rows):
            data = dict(data)
            pk = data.pop('id', None)
            if pk is not None:
                if pk not in existing:
                    raise serializers.ValidationError({'results': [f'Result {pk} does not belong to this report.']})
                item = existing[pk]
                for key, value in data.items():
                    setattr(item, key, value)
                item.position = position
                item.save()
                keep.add(pk)
            else:
                LabResult.objects.create(report=report, position=position, **data)
        for pk, item in existing.items():
            if pk not in keep:
                item.delete()


class ScanSerializer(serializers.Serializer):
    document = serializers.FileField()
    method = serializers.ChoiceField(choices=services.METHODS, default=services.METHOD_LOCAL)
    ai_consent = serializers.BooleanField(default=False)


class AnalyteSerializer(serializers.ModelSerializer):
    results = serializers.SerializerMethodField()

    class Meta:
        model = LabAnalyte
        fields = ('id', 'name', 'unit', 'results')

    def get_results(self, obj):
        return getattr(obj, 'confirmed_count', None)


def explanation_data(report, explanation=None):
    """API view of an explanation: rendered from the catalog; nothing if stale."""
    shown = services.render_explanation(report, explanation)
    exp = shown['explanation']
    if exp is None:
        return None
    return {'id': exp.id, 'state': shown['state'], 'status': exp.status, 'model': exp.model,
            'catalog_version': exp.catalog_version, 'consent_at': exp.consent_at,
            'created_at': exp.created_at, 'message': shown.get('message', ''),
            'not_shown_count': exp.rejected_count if shown['state'] == 'current' else None,
            'items': shown['items'], 'note': services.EXPLANATION_NOTE}


class VersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LabReportVersion
        fields = ('number', 'kind', 'created_at', 'snapshot', 'changes')
