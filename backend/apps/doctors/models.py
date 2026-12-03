"""Doctors & Clinics.

* Directory data (clinics, doctors) belongs to a pharmacies.DataSource:
  DEMO (fictional), OpenStreetMap (directory facts only), manual (registered in
  MY HEALTH). "Verified" is a separate, documented status that only staff can
  set through VerificationRecord — never by a provider and never by a source.
* Appointments, reviews and conversations belong to a PATIENT MEDICAL PROFILE
  (``patient`` = the profile account, also a family member's) and record the
  ACCOUNT that acted. Providers see only what concerns their own appointments.
* Prices, ratings and availability are shown only when they really exist;
  ratings come only from published reviews of completed appointments.
"""

import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.accounts.models import City, Country
from apps.pharmacies.models import DataSource
from apps.prescriptions.models import get_private_storage
from django.utils.translation import gettext, gettext_lazy

LANGUAGES = [('en', 'English'), ('ru', 'Russian'), ('tg', 'Tajik'), ('uz', 'Uzbek'), ('kk', 'Kazakh'),
             ('ky', 'Kyrgyz'), ('tr', 'Turkish'), ('de', 'German'), ('ar', 'Arabic'), ('fa', 'Persian')]
LANGUAGE_CODES = {code for code, _ in LANGUAGES}


class VerificationStatus(models.TextChoices):
    UNVERIFIED = 'unverified', gettext_lazy('Not verified')
    VERIFIED = 'verified', gettext_lazy('Verified by MY HEALTH')


class Specialty(models.Model):
    """Configurable list (admin): new specialties need no code change."""

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name_plural = 'specialties'

    @property
    def label(self):
        """Display name in the active language (the stored ``name``/``code`` are unchanged)."""
        return gettext(self.name)

    def __str__(self):
        return self.label


class Clinic(models.Model):
    class Kind(models.TextChoices):
        HOSPITAL = 'hospital', gettext_lazy('Hospital')
        PRIVATE_CLINIC = 'private_clinic', gettext_lazy('Private clinic')
        PUBLIC_CLINIC = 'public_clinic', gettext_lazy('Public clinic')
        DIAGNOSTIC = 'diagnostic', gettext_lazy('Diagnostic centre')
        LABORATORY = 'laboratory', gettext_lazy('Laboratory')
        DENTAL = 'dental', gettext_lazy('Dental clinic')
        OTHER = 'other', gettext_lazy('Medical facility')

    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='clinics')
    external_id = models.CharField(max_length=80)
    name = models.CharField(max_length=160)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.OTHER)
    description = models.TextField(blank=True)
    country = models.ForeignKey(Country, on_delete=models.PROTECT, related_name='+')
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name='clinics')
    address = models.CharField(max_length=255, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    phone = models.CharField(max_length=60, blank=True)
    website = models.URLField(blank=True)
    opening_hours = models.CharField(max_length=255, blank=True, help_text=gettext_lazy('As published by the source.'))
    specialties = models.ManyToManyField(Specialty, blank=True, related_name='clinics')
    services = models.JSONField(default=list, blank=True, help_text=gettext_lazy('Short service names, as published.'))
    verification_status = models.CharField(max_length=10, choices=VerificationStatus.choices,
                                           default=VerificationStatus.UNVERIFIED, editable=False)
    is_active = models.BooleanField(default=True, db_index=True)
    data_updated_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'], name='unique_clinic_per_source')]
        indexes = [models.Index(fields=['city', 'is_active'])]

    def __str__(self):
        return self.name

    @property
    def is_demo(self):
        return self.source.is_demo

    @property
    def has_location(self):
        return self.latitude is not None and self.longitude is not None

    def clean(self):
        if self.city_id and self.country_id and self.city.country_id != self.country_id:
            raise ValidationError({'city': gettext('The city does not belong to the country.')})
        if (self.latitude is None) != (self.longitude is None):
            raise ValidationError(gettext('Give both latitude and longitude, or neither.'))
        if self.latitude is not None and not (-90 <= self.latitude <= 90 and -180 <= self.longitude <= 180):
            raise ValidationError(gettext('Coordinates are out of range.'))
        if self.website and not self.website.startswith(('https://', 'http://')):
            raise ValidationError({'website': gettext('Only http(s) links are allowed.')})


def doctor_photo_to(instance, filename):
    return f'doctor_photos/{uuid.uuid4().hex}.jpg'


class Doctor(models.Model):
    source = models.ForeignKey(DataSource, on_delete=models.PROTECT, related_name='doctors')
    external_id = models.CharField(max_length=80)
    full_name = models.CharField(max_length=150)
    photo = models.ImageField(storage=get_private_storage, upload_to=doctor_photo_to, null=True, blank=True)
    specialties = models.ManyToManyField(Specialty, related_name='doctors')
    qualifications = models.TextField(blank=True)
    experience_years = models.PositiveSmallIntegerField(null=True, blank=True,
                                                        validators=[MaxValueValidator(70)])
    languages = models.JSONField(default=list, blank=True)
    clinics = models.ManyToManyField(Clinic, blank=True, related_name='doctors')
    consultation_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                             validators=[MinValueValidator(0)])
    currency = models.CharField(max_length=3, blank=True)
    description = models.TextField(blank=True)
    # Provider account — linked ONLY by staff approval (ProviderApplication).
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='doctor_profile', editable=False)
    verification_status = models.CharField(max_length=10, choices=VerificationStatus.choices,
                                           default=VerificationStatus.UNVERIFIED, editable=False)
    accepts_appointments = models.BooleanField(default=True)
    accepts_messages = models.BooleanField(default=True)
    appointment_minutes = models.PositiveSmallIntegerField(default=30,
                                                           validators=[MinValueValidator(10), MaxValueValidator(240)])
    timezone = models.CharField(max_length=64, default='UTC')
    is_active = models.BooleanField(default=True, db_index=True)
    data_updated_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['full_name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['source', 'external_id'], name='unique_doctor_per_source'),
            models.CheckConstraint(condition=Q(consultation_price__gte=0) | Q(consultation_price__isnull=True),
                                   name='doctor_price_not_negative'),
        ]

    def __str__(self):
        return self.full_name

    @property
    def is_demo(self):
        return self.source.is_demo

    @property
    def is_verified(self):
        return self.verification_status == VerificationStatus.VERIFIED

    @property
    def tz(self):
        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo('UTC')

    @property
    def language_labels(self):
        names = dict(LANGUAGES)
        return [names.get(code, code) for code in self.languages]

    def clean(self):
        if not isinstance(self.languages, list) or not set(self.languages) <= LANGUAGE_CODES:
            raise ValidationError({'languages': gettext('Unknown language code.')})
        if self.consultation_price is not None and not self.currency:
            raise ValidationError({'currency': gettext('A price needs a currency.')})
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValidationError({'timezone': gettext('Unknown time zone.')})


class VerificationRecord(models.Model):
    """The documented check behind a "verified" status (staff only)."""

    class Method(models.TextChoices):
        REGISTRY = 'registry', gettext_lazy('Checked in an official professional/licensing registry')
        DOCUMENTS = 'documents', gettext_lazy('Licence documents reviewed by staff')
        PARTNER = 'partner', gettext_lazy('Confirmed by a contracted partner institution')

    doctor = models.ForeignKey(Doctor, null=True, blank=True, on_delete=models.CASCADE, related_name='verifications')
    clinic = models.ForeignKey(Clinic, null=True, blank=True, on_delete=models.CASCADE, related_name='verifications')
    method = models.CharField(max_length=10, choices=Method.choices)
    reference = models.CharField(max_length=200, help_text=gettext_lazy('Registry entry or document reference (no copies).'))
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    verified_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-verified_at']
        constraints = [models.CheckConstraint(
            condition=(Q(doctor__isnull=False, clinic__isnull=True) | Q(doctor__isnull=True, clinic__isnull=False)),
            name='verification_one_target')]


class ProviderApplication(models.Model):
    """A user asks to act as a provider. Only staff can approve it."""

    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Waiting for review')
        UNDER_REVIEW = 'under_review', gettext_lazy('Under review')
        APPROVED = 'approved', gettext_lazy('Approved')
        REJECTED = 'rejected', gettext_lazy('Rejected')
        SUSPENDED = 'suspended', gettext_lazy('Suspended')
        EXPIRED = 'expired', gettext_lazy('Expired')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='provider_applications')
    doctor = models.ForeignKey(Doctor, null=True, blank=True, on_delete=models.CASCADE, related_name='applications',
                               help_text=gettext_lazy('An existing directory entry the applicant says is them.'))
    full_name = models.CharField(max_length=150)
    specialty = models.ForeignKey(Specialty, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    licence_reference = models.CharField(max_length=120, help_text=gettext_lazy('Licence/registry number for staff to check.'))
    message = models.TextField(blank=True, max_length=1000)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    decision_reason = models.CharField(max_length=500, blank=True,
                                       help_text=gettext_lazy('Why staff took the last decision (shown to staff only).'))
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


# ---------------------------------------------------------------- schedules

class WorkingHours(models.Model):
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name='working_hours')
    clinic = models.ForeignKey(Clinic, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    weekday = models.PositiveSmallIntegerField(validators=[MaxValueValidator(6)], help_text=gettext_lazy('0 = Monday'))
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ['weekday', 'start_time']
        constraints = [models.CheckConstraint(condition=Q(end_time__gt=models.F('start_time')),
                                              name='working_hours_end_after_start'),
                       models.CheckConstraint(condition=Q(weekday__lte=6), name='working_hours_weekday_range')]


class ScheduleBreak(models.Model):
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name='breaks')
    weekday = models.PositiveSmallIntegerField(validators=[MaxValueValidator(6)])
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ['weekday', 'start_time']
        constraints = [models.CheckConstraint(condition=Q(end_time__gt=models.F('start_time')),
                                              name='break_end_after_start'),
                       models.CheckConstraint(condition=Q(weekday__lte=6), name='break_weekday_range')]


class TimeOff(models.Model):
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name='time_off')
    start_date = models.DateField()
    end_date = models.DateField()
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ['start_date']
        constraints = [models.CheckConstraint(condition=Q(end_date__gte=models.F('start_date')),
                                              name='time_off_end_after_start')]


# ---------------------------------------------------------------- appointments

class Appointment(models.Model):
    class Status(models.TextChoices):
        REQUESTED = 'requested', gettext_lazy('Requested — not confirmed')
        CONFIRMED = 'confirmed', gettext_lazy('Confirmed by the provider')
        REJECTED = 'rejected', gettext_lazy('Rejected by the provider')
        CANCELLED = 'cancelled', gettext_lazy('Cancelled')
        COMPLETED = 'completed', gettext_lazy('Completed')

    class Kind(models.TextChoices):
        CONSULTATION = 'consultation', gettext_lazy('Consultation')
        FOLLOW_UP = 'follow_up', gettext_lazy('Follow-up visit')
        CHECKUP = 'checkup', gettext_lazy('Check-up')
        TEST = 'test', gettext_lazy('Test or procedure')

    patient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='appointments',
                                help_text=gettext_lazy('The medical profile the appointment is for.'))
    doctor = models.ForeignKey(Doctor, on_delete=models.PROTECT, related_name='appointments')
    clinic = models.ForeignKey(Clinic, null=True, blank=True, on_delete=models.PROTECT, related_name='appointments')
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    kind = models.CharField(max_length=14, choices=Kind.choices, default=Kind.CONSULTATION)
    reason = models.CharField(max_length=1000, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    is_simulated = models.BooleanField(default=False, help_text=gettext_lazy('DEMO provider: nothing real is booked.'))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-starts_at', '-id']
        constraints = [
            # Concurrency guard (also under races): one CONFIRMED appointment per doctor and start time.
            models.UniqueConstraint(fields=['doctor', 'starts_at'], condition=Q(status='confirmed'),
                                    name='one_confirmed_per_doctor_slot'),
            models.UniqueConstraint(fields=['patient', 'doctor', 'starts_at'],
                                    condition=Q(status__in=['requested', 'confirmed']),
                                    name='one_open_request_per_patient_slot'),
            models.CheckConstraint(condition=Q(ends_at__gt=models.F('starts_at')), name='appointment_end_after_start'),
        ]
        indexes = [models.Index(fields=['doctor', 'status', 'starts_at']),
                   models.Index(fields=['patient', 'starts_at'])]

    def __str__(self):
        return f'{self.doctor} {self.starts_at:%Y-%m-%d %H:%M} ({self.status})'

    @property
    def is_open(self):
        return self.status in (self.Status.REQUESTED, self.Status.CONFIRMED)


class AppointmentEvent(models.Model):
    """History of an appointment: every status change and who made it."""

    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name='events')
    from_status = models.CharField(max_length=10, blank=True)
    to_status = models.CharField(max_length=10)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    actor_role = models.CharField(max_length=10)        # patient | provider | system
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    @property
    def to_label(self):
        return Appointment.Status(self.to_status).label if self.to_status in Appointment.Status.values else self.to_status


# ---------------------------------------------------------------- reviews

class Review(models.Model):
    class Status(models.TextChoices):
        PUBLISHED = 'published', gettext_lazy('Published')
        HIDDEN = 'hidden', gettext_lazy('Hidden after a report — waiting for moderation')
        REJECTED = 'rejected', gettext_lazy('Removed by moderation')

    appointment = models.OneToOneField(Appointment, on_delete=models.CASCADE, related_name='review')
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name='reviews')
    clinic = models.ForeignKey(Clinic, null=True, blank=True, on_delete=models.SET_NULL, related_name='reviews')
    patient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='doctor_reviews')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.CharField(max_length=2000, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PUBLISHED, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name='review_rating_1_to_5')]


class ReviewReport(models.Model):
    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name='reports')
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['review', 'reporter'], name='one_report_per_user_review')]


# ---------------------------------------------------------------- messaging

class Conversation(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', gettext_lazy('Open')
        CLOSED = 'closed', gettext_lazy('Closed')

    patient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='doctor_conversations')
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name='conversations')
    appointment = models.ForeignKey(Appointment, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    status = models.CharField(max_length=6, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    last_message_at = models.DateTimeField(null=True, blank=True)
    patient_read_at = models.DateTimeField(null=True, blank=True)
    provider_read_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='+')

    class Meta:
        ordering = ['-last_message_at', '-created_at']
        constraints = [models.UniqueConstraint(fields=['patient', 'doctor'], condition=Q(status='open'),
                                               name='one_open_conversation_per_pair')]


class Message(models.Model):
    MAX_LENGTH = 2000

    class SenderRole(models.TextChoices):
        PATIENT = 'patient', gettext_lazy('Patient side')
        PROVIDER = 'provider', gettext_lazy('Provider')

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='messages')
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    sender_role = models.CharField(max_length=8, choices=SenderRole.choices)
    body = models.CharField(max_length=MAX_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['created_at', 'id']
