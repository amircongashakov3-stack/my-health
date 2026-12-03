from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers

from . import services
from .models import Prescription, PrescriptionItem
from django.utils.translation import gettext


class PrescriptionItemSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False)
    form_label = serializers.CharField(source='get_form_display', read_only=True)

    class Meta:
        model = PrescriptionItem
        fields = ('id', 'medicine_name', 'strength', 'form', 'form_label', 'instructions',
                  'quantity', 'duration', 'verified', 'was_recognised', 'source_text',
                  'recognition_confidence', 'recognition_issues')
        read_only_fields = ('was_recognised', 'source_text', 'recognition_confidence',
                            'recognition_issues')


class DocumentInfoSerializer(serializers.Serializer):
    content_type = serializers.CharField()
    pages = serializers.IntegerField()
    size = serializers.IntegerField()
    uploaded_at = serializers.DateTimeField()


class PrescriptionSerializer(serializers.ModelSerializer):
    items = PrescriptionItemSerializer(many=True, required=False)
    document = serializers.SerializerMethodField()
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    confirmation_problems = serializers.SerializerMethodField()

    class Meta:
        model = Prescription
        fields = ('id', 'title', 'doctor_name', 'clinic_name', 'issued_on', 'notes', 'status',
                  'status_label', 'source', 'recognition_status', 'recognition_provider',
                  'recognition_message', 'recognised_text', 'ai_consent_at', 'confirmed_at',
                  'created_at', 'updated_at', 'document', 'items', 'confirmation_problems')
        read_only_fields = ('status', 'source', 'recognition_status', 'recognition_provider',
                            'recognition_message', 'recognised_text', 'ai_consent_at',
                            'confirmed_at', 'created_at', 'updated_at')

    def get_document(self, obj):
        doc = obj.document
        if doc is None:
            return None
        request = self.context.get('request')
        url = reverse('prescriptions_api:prescription-document', args=[obj.pk])
        return {**DocumentInfoSerializer(doc).data,
                'url': request.build_absolute_uri(url) if request else url}

    def get_confirmation_problems(self, obj):
        return services.confirmation_problems(obj) if obj.pk else []

    def validate_issued_on(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError(gettext('The issue date cannot be in the future.'))
        return value

    def validate_items(self, items):
        if len(items) > 30:
            raise serializers.ValidationError(gettext('At most 30 medicines per prescription.'))
        return items

    @transaction.atomic
    def create(self, validated_data):
        request = self.context['request']
        items = validated_data.pop('items', [])
        prescription = services.create_manual(request.user, request=request)
        for field, value in validated_data.items():
            setattr(prescription, field, value)
        prescription.save()
        self._replace_items(prescription, items)
        return prescription

    @transaction.atomic
    def update(self, instance, validated_data):
        items = validated_data.pop('items', None)
        changed = sorted(k for k, v in validated_data.items() if getattr(instance, k) != v)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if items is not None:
            self._replace_items(instance, items)
            changed.append('items')
        if changed:
            services.mark_edited(instance, request=self.context['request'], changed=changed)
        return instance

    def _replace_items(self, prescription, items):
        """Items with an ``id`` of this prescription are updated, new ones created,
        and items not listed are removed."""
        existing = {item.pk: item for item in prescription.items.all()}
        keep = set()
        for position, data in enumerate(items):
            data = dict(data)
            pk = data.pop('id', None)
            if pk is not None:
                if pk not in existing:
                    raise serializers.ValidationError(
                        {'items': [f'Item {pk} does not belong to this prescription.']})
                item = existing[pk]
                for field, value in data.items():
                    setattr(item, field, value)
                item.position = position
                item.save()
                keep.add(pk)
            else:
                PrescriptionItem.objects.create(prescription=prescription, position=position, **data)
        for pk, item in existing.items():
            if pk not in keep:
                item.delete()


class ScanRequestSerializer(serializers.Serializer):
    document = serializers.FileField()
    method = serializers.ChoiceField(choices=services.METHODS, default=services.METHOD_LOCAL)
    ai_consent = serializers.BooleanField(default=False)
