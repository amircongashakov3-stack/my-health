"""AI Health Assistant (Stage 11).

Conversations are private to the ACCOUNT that wrote them (``owner``) and
belong to exactly ONE medical profile (``profile`` — the person's own account
or a Family Health profile account). Nobody else — not other family members,
not doctors — can read them. Deleting a conversation deletes its messages and
context references; request metadata (no content) is kept for usage limits.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy


class AIConversation(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='ai_conversations',
                              help_text=gettext_lazy('The account that wrote the conversation (the only reader).'))
    profile = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='ai_profile_conversations',
                                help_text=gettext_lazy('The medical profile the conversation is about.'))
    title = models.CharField(max_length=120)
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', '-id']
        indexes = [models.Index(fields=['owner', 'profile', 'is_archived', 'updated_at'])]

    def __str__(self):
        return self.title


class AIMessage(models.Model):
    class Role(models.TextChoices):
        USER = 'user', gettext_lazy('You')
        ASSISTANT = 'assistant', gettext_lazy('AI assistant')
        APP = 'app', gettext_lazy('MY HEALTH (not AI)')

    class Status(models.TextChoices):
        COMPLETE = 'complete', gettext_lazy('Complete')
        PENDING = 'pending', gettext_lazy('Processing')
        FAILED = 'failed', gettext_lazy('Failed')
        UNAVAILABLE = 'unavailable', gettext_lazy('AI unavailable')

    MAX_LENGTH = 2000

    conversation = models.ForeignKey(AIConversation, on_delete=models.CASCADE, related_name='messages')
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField(blank=True, help_text=gettext_lazy('User text, or the validated AI answer text.'))
    data = models.JSONField(default=dict, blank=True,
                            help_text=gettext_lazy('Validated structured fields / app-generated cards. Never raw provider bodies.'))
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.COMPLETE)
    consent_at = models.DateTimeField(null=True, blank=True,
                                      help_text=gettext_lazy('When the user agreed to send this message (and its context) to AI.'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        indexes = [models.Index(fields=['conversation', 'created_at'])]


class AIContextReference(models.Model):
    """A record the user explicitly authorised for one AI request."""

    class Source(models.TextChoices):
        LAB_RESULT = 'lab_result', gettext_lazy('Confirmed lab result')
        PRESCRIPTION_ITEM = 'prescription_item', gettext_lazy('Confirmed prescription item')
        MEDICATION = 'medication', gettext_lazy('Medication record')
        DOSE = 'dose', gettext_lazy('Medication intake record')
        BLOOD_PRESSURE = 'blood_pressure', gettext_lazy('Blood pressure reading')
        APPOINTMENT = 'appointment', gettext_lazy('Appointment')

    message = models.ForeignKey(AIMessage, on_delete=models.CASCADE, related_name='context_refs')
    source_type = models.CharField(max_length=20, choices=Source.choices)
    object_id = models.PositiveBigIntegerField()
    ref_code = models.CharField(max_length=12, help_text=gettext_lazy('Opaque code sent to the AI instead of a database id.'))
    label = models.CharField(max_length=200, help_text=gettext_lazy('What the user saw in the list of included records.'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['message', 'ref_code'], name='unique_ref_code_per_message')]


class AIRequestMetadata(models.Model):
    """Diagnostics and usage counting. Holds NO message text, context or provider body."""

    class Status(models.TextChoices):
        OK = 'ok', gettext_lazy('Completed')
        FAILED = 'failed', gettext_lazy('Failed')
        UNAVAILABLE = 'unavailable', gettext_lazy('AI not connected')
        REJECTED = 'rejected', gettext_lazy('Answer rejected by validation')

    class ErrorCategory(models.TextChoices):
        NONE = '', gettext_lazy('None')
        NOT_CONFIGURED = 'not_configured', gettext_lazy('AI not configured')
        AUTH = 'auth', gettext_lazy('Provider rejected the key')
        RATE_LIMITED = 'rate_limited', gettext_lazy('Provider busy')
        TIMEOUT = 'timeout', gettext_lazy('Timeout or connection')
        PROVIDER = 'provider', gettext_lazy('Provider error')
        INVALID_OUTPUT = 'invalid_output', gettext_lazy('Invalid structured output')
        REFUSAL = 'refusal', gettext_lazy('Provider declined')

    request_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='ai_requests')
    message = models.ForeignKey(AIMessage, null=True, blank=True, on_delete=models.SET_NULL, related_name='requests')
    status = models.CharField(max_length=12, choices=Status.choices)
    model = models.CharField(max_length=80, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    error_category = models.CharField(max_length=16, choices=ErrorCategory.choices, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['owner', 'created_at'])]
        constraints = [models.CheckConstraint(condition=Q(status='ok') | ~Q(error_category=''),
                                              name='failed_request_has_category')]
