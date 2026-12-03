"""Smart Notifications Center (Stage 12).

* ``Notification`` — one message for ONE recipient account. ``profile`` is the
  medical profile it is about (the recipient's own account, a Family Health
  profile, or empty for account/system messages). Access to a family profile is
  re-checked every time a notification is listed, opened or delivered.
* Text: ``title``/``body`` are shown inside the signed-in app. ``preview_*``
  is the privacy-safe text used for external channels (e-mail, future push)
  unless the user explicitly allows details there. No medicine names, lab
  values or message contents in previews.
* Links are never stored as URLs: ``link`` is a key of a fixed allow-list and
  ``link_args`` its ids; URLs are built with Django's routing when shown.
* ``NotificationDelivery`` — one row per external channel and notification
  (in-app needs no delivery row: it is shown in the app).
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext, gettext_lazy


class Category(models.TextChoices):
    MEDICATION = 'medication', gettext_lazy('Medication')
    LAB = 'lab', gettext_lazy('Laboratory reports')
    PRESCRIPTION = 'prescription', gettext_lazy('Prescriptions')
    APPOINTMENT = 'appointment', gettext_lazy('Appointments')
    FAMILY = 'family', gettext_lazy('Family Health')
    MESSAGE = 'message', gettext_lazy('Messages')
    ASSISTANT = 'assistant', gettext_lazy('AI Assistant')
    SLEEP = 'sleep', gettext_lazy('Sleep & Recovery')
    SECURITY = 'security', gettext_lazy('Account security')
    SYSTEM = 'system', gettext_lazy('System announcements')


class Priority(models.TextChoices):
    LOW = 'low', gettext_lazy('Low')
    NORMAL = 'normal', gettext_lazy('Normal')
    HIGH = 'high', gettext_lazy('High')          # never an emergency — see README


class Notification(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                  related_name='center_notifications')
    profile = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                                related_name='center_profile_notifications',
                                help_text=gettext_lazy('Medical profile the notification is about (empty: account/system).'))
    category = models.CharField(max_length=14, choices=Category.choices, db_index=True)
    kind = models.CharField(max_length=40, help_text=gettext_lazy('Event type, e.g. dose_upcoming, appointment_confirmed.'))
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.NORMAL)
    title = models.CharField(max_length=140)
    body = models.CharField(max_length=400, blank=True)
    preview_title = models.CharField(max_length=140, help_text=gettext_lazy('Privacy-safe text for external channels.'))
    preview_body = models.CharField(max_length=200, blank=True)
    source_module = models.CharField(max_length=20)
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    link = models.CharField(max_length=30, blank=True, help_text=gettext_lazy('Key of the internal link allow-list.'))
    link_args = models.JSONField(default=list, blank=True)
    is_demo = models.BooleanField(default=False, help_text=gettext_lazy('About a simulated DEMO provider.'))
    dedupe_key = models.CharField(max_length=120)
    scheduled_for = models.DateTimeField(db_index=True, help_text=gettext_lazy('Not shown before this time.'))
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True, help_text=gettext_lazy('Obsolete (e.g. the dose was recorded).'))
    legacy_id = models.PositiveBigIntegerField(null=True, blank=True,
                                               help_text=gettext_lazy('Stage 5 reminders.Notification mirrored into the center.'))

    class Meta:
        ordering = ['-scheduled_for', '-id']
        constraints = [
            models.UniqueConstraint(fields=['recipient', 'dedupe_key'], name='one_center_notification_per_event'),
            models.CheckConstraint(condition=Q(expires_at__isnull=True) | Q(expires_at__gt=models.F('scheduled_for')),
                                   name='notification_expires_after_schedule'),
        ]
        indexes = [models.Index(fields=['recipient', 'read_at', 'scheduled_for']),
                   models.Index(fields=['recipient', 'category', 'scheduled_for']),
                   models.Index(fields=['source_type', 'source_id'])]

    def __str__(self):
        return f'{self.category}: {self.preview_title}'


class NotificationPreference(models.Model):
    """Per category and channel. Missing row = the category's default."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_prefs')
    category = models.CharField(max_length=14, choices=Category.choices)
    in_app = models.BooleanField(default=True)
    email = models.BooleanField(default=False)
    push = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'category'], name='one_preference_per_category'),
            # Account security messages are essential: always shown in the app.
            models.CheckConstraint(condition=~Q(category='security') | Q(in_app=True), name='security_always_in_app'),
        ]


class NotificationSettings(models.Model):
    """General settings of one account (quiet hours, privacy, reminder options)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_settings')
    quiet_hours_enabled = models.BooleanField(default=False)
    quiet_start = models.TimeField(null=True, blank=True)
    quiet_end = models.TimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64, blank=True, help_text=gettext_lazy('Empty = the time zone of the account.'))
    show_details_in_external = models.BooleanField(
        default=False, help_text=gettext_lazy('Include medicine names, lab and appointment details in e-mail/push previews.'))
    dose_lead_minutes = models.PositiveSmallIntegerField(default=15, help_text=gettext_lazy('0 = no "upcoming dose" reminder.'))
    unrecorded_dose_reminders = models.BooleanField(default=True)
    course_end_reminders = models.BooleanField(default=True)
    appointment_lead_hours = models.PositiveSmallIntegerField(default=24, help_text=gettext_lazy('0 = no appointment reminder.'))
    family_notifications = models.BooleanField(
        default=False, help_text=gettext_lazy('Receive notifications about family profiles you may manage (not as owner).'))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(dose_lead_minutes__lte=240), name='dose_lead_max_4h'),
            models.CheckConstraint(condition=Q(appointment_lead_hours__lte=168), name='appointment_lead_max_7d'),
            models.CheckConstraint(condition=Q(quiet_hours_enabled=False) |
                                   (Q(quiet_start__isnull=False) & Q(quiet_end__isnull=False)),
                                   name='quiet_hours_need_times'),
        ]

    def clean(self):
        if self.quiet_hours_enabled and (self.quiet_start is None or self.quiet_end is None):
            raise ValidationError(gettext('Choose when quiet hours start and end.'))
        if self.quiet_hours_enabled and self.quiet_start == self.quiet_end:
            raise ValidationError(gettext('Quiet hours must not start and end at the same time.'))


class NotificationDelivery(models.Model):
    class Channel(models.TextChoices):
        EMAIL = 'email', gettext_lazy('E-mail')
        PUSH = 'push', gettext_lazy('Push (not available yet)')

    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Waiting')
        SENDING = 'sending', gettext_lazy('Being sent')
        SENT = 'sent', gettext_lazy('Sent')
        FAILED = 'failed', gettext_lazy('Failed')
        SKIPPED = 'skipped', gettext_lazy('Skipped')
        CANCELLED = 'cancelled', gettext_lazy('Cancelled')

    class Error(models.TextChoices):
        NONE = '', gettext_lazy('None')
        NOT_CONFIGURED = 'not_configured', gettext_lazy('Channel not configured')
        NO_ADDRESS = 'no_address', gettext_lazy('No address')
        TRANSPORT = 'transport', gettext_lazy('Transport error')
        ACCESS = 'access', gettext_lazy('Recipient no longer authorised')
        PREFERENCE = 'preference', gettext_lazy('Turned off by the recipient')
        OBSOLETE = 'obsolete', gettext_lazy('Notification no longer relevant')
        EXPIRED = 'expired', gettext_lazy('Expired')

    MAX_ATTEMPTS = 3

    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name='deliveries')
    channel = models.CharField(max_length=8, choices=Channel.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    scheduled_at = models.DateTimeField(db_index=True)
    locked_until = models.DateTimeField(null=True, blank=True, help_text=gettext_lazy('Claimed by a worker until this time.'))
    delivered_at = models.DateTimeField(null=True, blank=True)
    error_category = models.CharField(max_length=16, choices=Error.choices, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['notification', 'channel'], name='one_delivery_per_channel'),
            models.CheckConstraint(condition=Q(attempts__lte=3), name='delivery_attempts_max_3'),
        ]
        indexes = [models.Index(fields=['status', 'scheduled_at'])]


class Announcement(models.Model):
    """System announcement written by staff; published to every active account in-app."""

    class Audience(models.TextChoices):
        ALL = 'all', gettext_lazy('All active accounts')
        PATIENTS = 'patients', gettext_lazy('Accounts without provider access')
        PROVIDERS = 'providers', gettext_lazy('Approved provider accounts')
        COUNTRY = 'country', gettext_lazy('Accounts in one country')
        LANGUAGE = 'language', gettext_lazy('Accounts using one interface language')

    title = models.CharField(max_length=140)                  # English (fallback)
    message = models.CharField(max_length=400)
    title_ru = models.CharField(max_length=140, blank=True)
    message_ru = models.CharField(max_length=400, blank=True)
    title_tg = models.CharField(max_length=140, blank=True)
    message_tg = models.CharField(max_length=400, blank=True)
    # Stage 15: non-sensitive audience only — never diagnoses or medical records.
    audience = models.CharField(max_length=10, choices=Audience.choices, default=Audience.ALL)
    audience_country = models.ForeignKey('accounts.Country', null=True, blank=True, on_delete=models.PROTECT,
                                         related_name='+')
    audience_language = models.CharField(max_length=8, blank=True)
    publish_at = models.DateTimeField(null=True, blank=True,
                                      help_text=gettext_lazy('Empty = publish when confirmed. Scheduled announcements are '
                                                             'published by the notification scheduler run.'))
    expires_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True,
                                       help_text=gettext_lazy('When an administrator confirmed publication. '
                                                              'Empty = draft.'))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    @property
    def state(self):
        from django.utils import timezone
        now = timezone.now()
        if self.expires_at and self.expires_at <= now:
            return 'expired'
        if self.published_at:
            return 'published'
        return 'scheduled' if self.approved_at else 'draft'

    def text_for(self, language):
        """(title, message) in the recipient's language; English when that translation is empty."""
        title = getattr(self, f'title_{language}', '') if language in ('ru', 'tg') else ''
        message = getattr(self, f'message_{language}', '') if language in ('ru', 'tg') else ''
        return (title or self.title), (message or self.message)

    def __str__(self):
        return self.title
