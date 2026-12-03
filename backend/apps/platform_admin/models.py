"""Stage 15 — platform administration.

Administrative capabilities are ordinary Django permissions (``platform_admin.<codename>``)
attached to Django groups (the administrative roles). They give access to OPERATIONAL data
only; no capability opens patients' medical records (see docs/administration.md).
"""

import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

CAPABILITIES = [
    ('view_dashboard', gettext_lazy('Open the administration dashboard')),
    ('view_users', gettext_lazy('See the account list and non-medical account details')),
    ('manage_users', gettext_lazy('Suspend and reactivate accounts, revoke sessions')),
    ('manage_roles', gettext_lazy('Assign administrative roles')),
    ('manage_providers', gettext_lazy('Provider applications, verification, doctor and clinic directory')),
    ('moderate_content', gettext_lazy('Moderate reviews and reported content')),
    ('manage_directory', gettext_lazy('Pharmacy directory, data sources and reported directory information')),
    ('manage_catalog', gettext_lazy('Medical reference catalogs and specialties')),
    ('manage_geography', gettext_lazy('Countries and cities')),
    ('handle_tickets', gettext_lazy('Support tickets and internal notes')),
    ('manage_announcements', gettext_lazy('System announcements')),
    ('view_notifications_ops', gettext_lazy('Notification delivery statistics')),
    ('retry_notifications', gettext_lazy('Retry failed notification deliveries')),
    ('view_ai_ops', gettext_lazy('AI operational statistics')),
    ('view_analytics', gettext_lazy('Platform analytics')),
    ('view_audit', gettext_lazy('Security audit log')),
    ('export_audit', gettext_lazy('Export audit metadata')),
    ('view_config', gettext_lazy('System configuration overview')),
    ('manage_feature_flags', gettext_lazy('Feature flags')),
    ('view_translations', gettext_lazy('Translation status and glossary')),
]


class Capability(models.Model):
    """Holds the administrative permissions; no table (unmanaged, never queried)."""

    class Meta:
        managed = False
        db_table = 'platform_admin_capability_unused'
        default_permissions = ()
        permissions = CAPABILITIES


def ticket_reference():
    return 'T-' + secrets.token_hex(4).upper()


class SupportTicket(models.Model):
    class Category(models.TextChoices):
        ACCOUNT = 'account', gettext_lazy('Account and sign-in')
        TECHNICAL = 'technical', gettext_lazy('Technical problem')
        DIRECTORY = 'directory', gettext_lazy('Pharmacy or doctor directory')
        PRIVACY = 'privacy', gettext_lazy('Privacy and data')
        OTHER = 'other', gettext_lazy('Other')

    class Status(models.TextChoices):
        OPEN = 'open', gettext_lazy('Open')
        IN_PROGRESS = 'in_progress', gettext_lazy('In progress')
        WAITING = 'waiting_user', gettext_lazy('Waiting for user')
        RESOLVED = 'resolved', gettext_lazy('Resolved')
        CLOSED = 'closed', gettext_lazy('Closed')

    class Priority(models.TextChoices):
        LOW = 'low', gettext_lazy('Low')
        NORMAL = 'normal', gettext_lazy('Normal')
        HIGH = 'high', gettext_lazy('High')

    reference = models.CharField(max_length=12, unique=True, default=ticket_reference, editable=False)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='support_tickets')
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.OTHER)
    subject = models.CharField(max_length=140)
    message = models.TextField(max_length=4000)
    status = models.CharField(max_length=14, choices=Status.choices, default=Status.OPEN, db_index=True)
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.NORMAL)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='assigned_tickets')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-updated_at']
        indexes = [models.Index(fields=['requester', 'status'])]

    def __str__(self):
        return self.reference


class TicketMessage(models.Model):
    """A reply on a ticket. ``is_internal`` notes are NEVER shown to the requester."""

    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name='messages')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    from_staff = models.BooleanField(default=False)
    is_internal = models.BooleanField(default=False)
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        constraints = [models.CheckConstraint(condition=Q(is_internal=False) | Q(from_staff=True),
                                              name='internal_note_only_from_staff')]


class DirectoryReport(models.Model):
    """A user reports incorrect directory information (pharmacy, doctor, clinic)."""

    class Target(models.TextChoices):
        PHARMACY = 'pharmacy', gettext_lazy('Pharmacy')
        DOCTOR = 'doctor', gettext_lazy('Doctor')
        CLINIC = 'clinic', gettext_lazy('Clinic')

    class Status(models.TextChoices):
        OPEN = 'open', gettext_lazy('Open')
        FIXED = 'fixed', gettext_lazy('Corrected')
        DISMISSED = 'dismissed', gettext_lazy('Dismissed')

    target_type = models.CharField(max_length=10, choices=Target.choices)
    target_id = models.PositiveBigIntegerField()
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    handled_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['target_type', 'target_id'])]


class FeatureFlag(models.Model):
    """Operational switch for an OPTIONAL module (see services.FLAGS). Missing row = default (on)."""

    key = models.CharField(max_length=40, unique=True)
    enabled = models.BooleanField(default=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)


class JobRun(models.Model):
    """One run of a maintenance command (e.g. run_notifications); counts only, no content."""

    name = models.CharField(max_length=40, db_index=True)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    ok = models.BooleanField(default=False)
    stats = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-started_at']
