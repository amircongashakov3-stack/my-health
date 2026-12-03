"""Doctors & Clinics rules. Every function checks its own permissions.

Roles
* Patient side = whoever acts in the patient's medical profile. The Family
  Health middleware already resolved ``request.user`` (the profile) and checked
  the role for writes (appointments/conversations are registered in
  MEDICAL_NAMESPACES; caregivers may manage them, viewers only read).
* Provider = the account linked to a Doctor by staff approval. A provider sees
  only appointments and conversations of THEIR doctor profile, and never any
  other medical record of the patient.
* Staff = Django ``is_staff``: approves providers, verifies, moderates.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F, Q
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.pharmacies.currency import currency_for_country
from apps.pharmacies.models import DataSource

from . import scheduling
from .models import (Appointment, AppointmentEvent, Clinic, Conversation, Doctor, Message, ProviderApplication,
                     Review, ReviewReport, Specialty, VerificationRecord, VerificationStatus)
from django.utils.translation import gettext, gettext_lazy

S = Appointment.Status
MESSAGE_LIMIT = 20                       # per account per 10 minutes
MESSAGE_WINDOW = datetime.timedelta(minutes=10)
REQUEST_LIMIT = 10                       # appointment requests per account per 24 h
REPORT_LIMIT = 10                        # review reports per account per 24 h
APPLICATION_LIMIT = 3                    # provider applications per account per 24 h
EMERGENCY_NOTE = (gettext_lazy('Messages are not an emergency service and may be answered late. In an emergency call your local '
                  'emergency number.'))


class DoctorsError(Exception):
    """A refused action (message safe to show)."""


class Forbidden(DoctorsError):
    pass


class Conflict(DoctorsError):
    pass


class RateLimited(DoctorsError):
    pass


def _rate(qs, field, limit, window, message):
    if qs.filter(**{f'{field}__gte': timezone.now() - window}).count() >= limit:
        raise RateLimited(message)


# ---------------------------------------------------------------- directory

def active_clinics(city=None):
    qs = Clinic.objects.filter(is_active=True).select_related('source', 'city', 'country')
    if city is not None:
        qs = qs.filter(city=city, country_id=city.country_id)
    return qs


def with_ratings(qs, kind='doctor'):
    """Average and count of PUBLISHED reviews only; never invented."""
    published = Q(reviews__status=Review.Status.PUBLISHED)
    return qs.annotate(rating=Avg('reviews__rating', filter=published),
                       review_count=Count('reviews', filter=published, distinct=True))


def doctors_in_city(city):
    return (Doctor.objects.filter(is_active=True, clinics__city=city, clinics__is_active=True).distinct()
            .select_related('source').prefetch_related('specialties', 'clinics'))


def search_doctors(city, *, q='', specialty=None, language='', max_price=None, verified=None, sort='name'):
    """Doctors working at a clinic of ``city``. ``max_price`` compares only
    prices in the city's currency (never converted); unknown prices are
    excluded when a price filter is used and listed last when sorting."""
    qs = with_ratings(doctors_in_city(city))
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(clinics__name__icontains=q)).distinct()
    if specialty is not None:
        qs = qs.filter(specialties=specialty)
    currency = currency_for_country(city.country)
    if max_price is not None:
        qs = qs.filter(consultation_price__isnull=False, consultation_price__lte=max_price, currency=currency)
    if verified is True:
        qs = qs.filter(verification_status=VerificationStatus.VERIFIED)
    if sort == 'price':
        qs = qs.order_by(F('consultation_price').asc(nulls_last=True), 'full_name')
    elif sort == 'price_desc':
        qs = qs.order_by(F('consultation_price').desc(nulls_last=True), 'full_name')
    elif sort == 'rating':
        qs = qs.order_by(F('rating').desc(nulls_last=True), 'full_name')
    else:
        qs = qs.order_by('full_name')
    doctors = list(qs)
    if language:
        doctors = [d for d in doctors if language in (d.languages or [])]
    if sort in ('price', 'price_desc'):
        # Same-currency prices first; other currencies are never converted or mixed into the order.
        doctors.sort(key=lambda d: d.currency not in ('', currency) and d.consultation_price is not None)
    return doctors, currency


def search_clinics(city, *, q='', kind='', specialty=None):
    qs = with_ratings(active_clinics(city))
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(doctors__full_name__icontains=q)).distinct()
    if kind:
        qs = qs.filter(kind=kind)
    if specialty is not None:
        qs = qs.filter(Q(specialties=specialty) | Q(doctors__specialties=specialty)).distinct()
    return list(qs.order_by('name'))


def map_points(clinics):
    return [{'id': c.pk, 'name': c.name, 'lat': float(c.latitude), 'lng': float(c.longitude), 'address': c.address,
             'demo': c.is_demo} for c in clinics if c.has_location]


def source_label(source):
    if source.is_demo:
        return gettext('DEMO — fictional')
    if source.code == 'osm':
        return gettext('OpenStreetMap directory data')
    return gettext('Registered in MY HEALTH')


# ---------------------------------------------------------------- appointments

TRANSITIONS = {
    S.REQUESTED: {S.CONFIRMED: {'provider'}, S.REJECTED: {'provider'}, S.CANCELLED: {'patient', 'provider'}},
    S.CONFIRMED: {S.CANCELLED: {'patient', 'provider'}, S.COMPLETED: {'provider'}},
}


def _event(appointment, from_status, to_status, actor, role, note=''):
    AppointmentEvent.objects.create(appointment=appointment, from_status=from_status, to_status=to_status,
                                    actor=actor, actor_role=role, note=note[:300])


def request_appointment(patient, actor, doctor, starts_at, *, clinic=None, kind=Appointment.Kind.CONSULTATION,
                        reason='', request=None, now=None):
    """Create a REQUEST for a free, configured slot. Never shown as confirmed."""
    # ``patient`` is the medical profile resolved by the Family Health middleware
    # (own profile, or a family profile the actor may manage); ``actor`` is the account.
    now = now or timezone.now()
    if not doctor.is_active or not doctor.accepts_appointments:
        raise DoctorsError(gettext('This doctor does not accept appointment requests in MY HEALTH.'))
    if kind not in Appointment.Kind.values:
        raise ValidationError({'kind': gettext('Choose an appointment type.')})
    reason = (reason or '').strip()
    if len(reason) > 1000:
        raise ValidationError({'reason': gettext('At most 1000 characters.')})
    if clinic is not None and not doctor.clinics.filter(pk=clinic.pk, is_active=True).exists():
        raise ValidationError({'clinic': gettext('This doctor does not work at that clinic.')})
    slot = scheduling.find_slot(doctor, starts_at, now=now, clinic_id=clinic.pk if clinic else None)
    if slot is None:
        raise ValidationError({'starts_at': gettext('This time is not an available slot. Choose one of the listed times.')})
    _rate(Appointment.objects.filter(created_by=actor), 'created_at', REQUEST_LIMIT, datetime.timedelta(hours=24),
          gettext('Too many appointment requests today. Please try again tomorrow.'))
    clinic_id = clinic.pk if clinic else slot.clinic_id
    try:
        with transaction.atomic():
            appointment = Appointment.objects.create(
                patient=patient, doctor=doctor, clinic_id=clinic_id, starts_at=slot.starts_at, ends_at=slot.ends_at,
                kind=kind, reason=reason, status=S.REQUESTED, is_simulated=doctor.is_demo, created_by=actor)
            _event(appointment, '', S.REQUESTED, actor, 'patient')
    except IntegrityError:
        raise Conflict(gettext('You already have an open request for this time.'))
    log_action(AuditLog.Action.APPOINTMENT, request=request, user=patient, appointment=appointment.pk, step='request')
    return appointment


def provider_doctor(account):
    """The Doctor this account was approved for, or None."""
    if account is None or not getattr(account, 'is_authenticated', False) or account.is_family_profile:
        return None
    # Stage 15: a suspended provider application blocks provider access (the link is kept).
    return Doctor.objects.filter(user=account, is_active=True).exclude(
        applications__user=account, applications__status='suspended').first()


def change_status(appointment, to_status, actor, role, *, note='', request=None, now=None):
    """Validated transition. ``role`` must already be established by the caller
    ('patient' via the profile middleware, 'provider' via provider_doctor)."""
    now = now or timezone.now()
    allowed = TRANSITIONS.get(appointment.status, {})
    if to_status not in allowed:
        raise DoctorsError(gettext('An appointment that is "{lower}" cannot become "{lower2}".').format(lower=appointment.get_status_display().lower(), lower2=Appointment.Status(to_status).label.lower()))
    if role not in allowed[to_status]:
        raise Forbidden(gettext('You are not allowed to make this change.'))
    if to_status == S.COMPLETED and appointment.starts_at > now:
        raise DoctorsError(gettext('An appointment can be marked completed only after it started.'))
    with transaction.atomic():
        if to_status == S.CONFIRMED:
            # Take SQLite's write lock first so a concurrent confirmation waits and then sees this one.
            Doctor.objects.filter(pk=appointment.doctor_id).update(updated_at=now)
            Doctor.objects.select_for_update().filter(pk=appointment.doctor_id).first()
            clash = (Appointment.objects.filter(doctor_id=appointment.doctor_id, status=S.CONFIRMED,
                                                starts_at__lt=appointment.ends_at, ends_at__gt=appointment.starts_at)
                     .exclude(pk=appointment.pk).exists())
            if clash:
                raise Conflict(gettext('Another appointment is already confirmed at this time.'))
        try:
            with transaction.atomic():
                updated = Appointment.objects.filter(pk=appointment.pk, status=appointment.status).update(
                    status=to_status, updated_at=now)
        except IntegrityError:
            raise Conflict(gettext('Another appointment is already confirmed at this time.'))
        if not updated:
            raise Conflict(gettext('The appointment was changed meanwhile. Reload the page.'))
        _event(appointment, appointment.status, to_status, actor, role, note)
    log_action(AuditLog.Action.APPOINTMENT, request=request, user=appointment.patient if role == 'patient' else actor,
               appointment=appointment.pk, step=to_status, role=role)
    appointment.status = to_status
    return appointment


# ---------------------------------------------------------------- provider workflow

def apply_as_provider(user, data, request=None):
    if user.is_family_profile:
        raise Forbidden(gettext('Not allowed.'))
    if provider_doctor(user) is not None:
        raise DoctorsError(gettext('Your account is already a provider account.'))
    if ProviderApplication.objects.filter(user=user, status=ProviderApplication.Status.PENDING).exists():
        raise DoctorsError(gettext('You already have an application waiting for review.'))
    _rate(ProviderApplication.objects.filter(user=user), 'created_at', APPLICATION_LIMIT, datetime.timedelta(hours=24),
          gettext('Too many applications today.'))
    doctor = data.get('doctor')
    if doctor is not None and doctor.user_id:
        raise DoctorsError(gettext('This directory entry is already linked to an account.'))
    application = ProviderApplication.objects.create(
        user=user, doctor=doctor, full_name=data['full_name'][:150], specialty=data.get('specialty'),
        licence_reference=data['licence_reference'][:120], message=(data.get('message') or '')[:1000])
    log_action(AuditLog.Action.PROVIDER, request=request, user=user, application=application.pk, step='apply')
    return application


def _staff(user, capability='manage_providers'):
    """Django staff, or (Stage 15) an administrator holding the matching capability."""
    from apps.platform_admin.rbac import has_cap
    if not (user and user.is_authenticated and user.is_active and (user.is_staff or has_cap(user, capability))):
        raise Forbidden(gettext('Only staff can do this.'))


@transaction.atomic
def approve_application(staff, application, request=None):
    """Staff links the applicant's account to a doctor profile (provider access).
    This does NOT make the doctor verified."""
    _staff(staff)
    if staff.pk == application.user_id:
        raise Forbidden(gettext('Staff cannot approve their own application.'))
    if application.status != ProviderApplication.Status.PENDING:
        raise DoctorsError(gettext('This application is already decided.'))
    if provider_doctor(application.user) is not None:
        raise DoctorsError(gettext('The applicant already has a provider account.'))
    doctor = application.doctor
    if doctor is None:
        doctor = Doctor.objects.create(
            source=DataSource.objects.get(code='manual-providers'), external_id=f'application-{application.pk}',
            full_name=application.full_name, timezone=application.user.timezone or 'UTC',
            data_updated_at=timezone.now(), accepts_appointments=False)
        if application.specialty_id:
            doctor.specialties.add(application.specialty_id)
    elif doctor.user_id:
        raise DoctorsError(gettext('This directory entry is already linked to an account.'))
    Doctor.objects.filter(pk=doctor.pk).update(user=application.user)
    ProviderApplication.objects.filter(pk=application.pk).update(
        status=ProviderApplication.Status.APPROVED, reviewed_by=staff, reviewed_at=timezone.now(), doctor=doctor)
    log_action(AuditLog.Action.PROVIDER, request=request, user=staff, application=application.pk, doctor=doctor.pk,
               step='approve')
    return doctor


def reject_application(staff, application, request=None):
    _staff(staff)
    if application.status != ProviderApplication.Status.PENDING:
        raise DoctorsError(gettext('This application is already decided.'))
    ProviderApplication.objects.filter(pk=application.pk).update(
        status=ProviderApplication.Status.REJECTED, reviewed_by=staff, reviewed_at=timezone.now())
    log_action(AuditLog.Action.PROVIDER, request=request, user=staff, application=application.pk, step='reject')


@transaction.atomic
def verify(staff, *, doctor=None, clinic=None, method, reference, request=None):
    """The ONLY way to make a doctor or clinic "verified": a documented check by staff."""
    _staff(staff)
    if (doctor is None) == (clinic is None):
        raise ValidationError(gettext('Verify one doctor or one clinic.'))
    target = doctor or clinic
    if target.source.is_demo:
        raise DoctorsError(gettext('DEMO entries can never be verified.'))
    if method not in VerificationRecord.Method.values or not (reference or '').strip():
        raise ValidationError(gettext('A verification method and a reference are required.'))
    if doctor is not None and doctor.user_id == staff.pk:
        raise Forbidden(gettext('Staff cannot verify their own provider profile.'))
    record = VerificationRecord.objects.create(doctor=doctor, clinic=clinic, method=method,
                                               reference=reference.strip()[:200], verified_by=staff)
    type(target).objects.filter(pk=target.pk).update(verification_status=VerificationStatus.VERIFIED)
    log_action(AuditLog.Action.VERIFICATION, request=request, user=staff, doctor=getattr(doctor, 'pk', None),
               clinic=getattr(clinic, 'pk', None), step='verify', method=method)
    return record


@transaction.atomic
def revoke_verification(staff, *, doctor=None, clinic=None, request=None):
    _staff(staff)
    target = doctor or clinic
    VerificationRecord.objects.filter(doctor=doctor, clinic=clinic, revoked_at__isnull=True).update(
        revoked_at=timezone.now())
    type(target).objects.filter(pk=target.pk).update(verification_status=VerificationStatus.UNVERIFIED)
    log_action(AuditLog.Action.VERIFICATION, request=request, user=staff, doctor=getattr(doctor, 'pk', None),
               clinic=getattr(clinic, 'pk', None), step='revoke')


PROVIDER_EDITABLE = ('description', 'qualifications', 'experience_years', 'languages', 'consultation_price',
                     'currency', 'accepts_appointments', 'accepts_messages', 'appointment_minutes', 'timezone')


def update_provider_profile(account, data, request=None):
    """Only permitted professional fields; never name, verification, source or account."""
    doctor = provider_doctor(account)
    if doctor is None:
        raise Forbidden(gettext('This is not a provider account.'))
    for field in PROVIDER_EDITABLE:
        if field in data:
            setattr(doctor, field, data[field])
    doctor.currency = (doctor.currency or '').upper()
    doctor.full_clean(exclude=['source', 'external_id', 'photo', 'user', 'data_updated_at'])
    doctor.data_updated_at = timezone.now()
    doctor.save()
    log_action(AuditLog.Action.PROVIDER, request=request, user=account, doctor=doctor.pk, step='profile',
               fields=sorted(k for k in data if k in PROVIDER_EDITABLE))
    return doctor


# ---------------------------------------------------------------- reviews

def can_review(patient, appointment):
    return (appointment.patient_id == patient.pk and appointment.status == S.COMPLETED
            and not Review.objects.filter(appointment=appointment).exists())


def create_review(patient, actor, appointment, rating, comment='', request=None):
    if appointment.patient_id != patient.pk:
        raise Forbidden(gettext('Not your appointment.'))
    if appointment.status != S.COMPLETED:
        raise DoctorsError(gettext('You can review only after a completed appointment.'))
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        raise ValidationError({'rating': gettext('Choose 1 to 5 stars.')})
    if not 1 <= rating <= 5:
        raise ValidationError({'rating': gettext('Choose 1 to 5 stars.')})
    comment = (comment or '').strip()
    if len(comment) > 2000:
        raise ValidationError({'comment': gettext('At most 2000 characters.')})
    try:
        with transaction.atomic():
            review = Review.objects.create(appointment=appointment, doctor_id=appointment.doctor_id,
                                           clinic_id=appointment.clinic_id, patient=patient, created_by=actor,
                                           rating=rating, comment=comment)
    except IntegrityError:
        raise Conflict(gettext('This appointment has already been reviewed.'))
    log_action(AuditLog.Action.REVIEW, request=request, user=patient, review=review.pk, step='create')
    return review


def report_review(account, review, reason, request=None):
    """A report hides the review until staff decides (safety first)."""
    reason = (reason or '').strip()
    if not reason or len(reason) > 500:
        raise ValidationError({'reason': gettext('Describe the problem (up to 500 characters).')})
    _rate(ReviewReport.objects.filter(reporter=account), 'created_at', REPORT_LIMIT, datetime.timedelta(hours=24),
          gettext('Too many reports today.'))
    try:
        with transaction.atomic():
            ReviewReport.objects.create(review=review, reporter=account, reason=reason)
    except IntegrityError:
        raise Conflict(gettext('You already reported this review.'))
    Review.objects.filter(pk=review.pk, status=Review.Status.PUBLISHED).update(status=Review.Status.HIDDEN)
    log_action(AuditLog.Action.REVIEW, request=request, user=account, review=review.pk, step='report')


def moderate_review(staff, review, publish, request=None):
    _staff(staff, 'moderate_content')
    Review.objects.filter(pk=review.pk).update(status=Review.Status.PUBLISHED if publish else Review.Status.REJECTED)
    log_action(AuditLog.Action.REVIEW, request=request, user=staff, review=review.pk,
               step='publish' if publish else 'reject')


# ---------------------------------------------------------------- messaging

def can_message(doctor):
    return bool(doctor.is_active and doctor.accepts_messages and doctor.user_id and not doctor.is_demo)


def start_conversation(patient, actor, appointment, request=None):
    """Only about an existing appointment of this profile with this doctor, and
    only with a doctor that has an approved provider account."""
    if appointment.patient_id != patient.pk:
        raise Forbidden(gettext('Not your appointment.'))
    if appointment.status == S.REJECTED:
        raise DoctorsError(gettext('You cannot message about a rejected request.'))
    if not can_message(appointment.doctor):
        raise DoctorsError(gettext('This doctor does not receive messages in MY HEALTH.'))
    existing = Conversation.objects.filter(patient=patient, doctor=appointment.doctor,
                                           status=Conversation.Status.OPEN).first()
    if existing:
        return existing
    try:
        with transaction.atomic():
            conversation = Conversation.objects.create(patient=patient, doctor=appointment.doctor,
                                                       appointment=appointment, created_by=actor)
    except IntegrityError:
        return Conversation.objects.get(patient=patient, doctor=appointment.doctor, status=Conversation.Status.OPEN)
    log_action(AuditLog.Action.CONVERSATION, request=request, user=patient, conversation=conversation.pk, step='start')
    return conversation


def send_message(conversation, sender, role, body, request=None):
    if conversation.status != Conversation.Status.OPEN:
        raise DoctorsError(gettext('This conversation is closed.'))
    body = (body or '').strip()
    if not body:
        raise ValidationError({'body': gettext('Write a message.')})
    if len(body) > Message.MAX_LENGTH:
        raise ValidationError({'body': gettext('At most {MAX_LENGTH} characters.').format(MAX_LENGTH=Message.MAX_LENGTH)})
    _rate(Message.objects.filter(sender=sender), 'created_at', MESSAGE_LIMIT, MESSAGE_WINDOW,
          gettext('You are sending messages too quickly. Please wait a few minutes.'))
    now = timezone.now()
    message = Message.objects.create(conversation=conversation, sender=sender, sender_role=role, body=body)
    read_field = 'patient_read_at' if role == Message.SenderRole.PATIENT else 'provider_read_at'
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now, **{read_field: now})
    log_action(AuditLog.Action.CONVERSATION, request=request,
               user=conversation.patient if role == 'patient' else sender,
               conversation=conversation.pk, step='message', length=len(body))   # never the content
    return message


def mark_read(conversation, role):
    field = 'patient_read_at' if role == 'patient' else 'provider_read_at'
    Conversation.objects.filter(pk=conversation.pk).update(**{field: timezone.now()})


def unread(conversation, role):
    other = Message.SenderRole.PROVIDER if role == 'patient' else Message.SenderRole.PATIENT
    seen = conversation.patient_read_at if role == 'patient' else conversation.provider_read_at
    qs = conversation.messages.filter(sender_role=other)
    return qs.filter(created_at__gt=seen).count() if seen else qs.count()


def close_conversation(conversation, actor, role, request=None):
    if conversation.status == Conversation.Status.CLOSED:
        return
    Conversation.objects.filter(pk=conversation.pk).update(status=Conversation.Status.CLOSED,
                                                          closed_at=timezone.now(), closed_by=actor)
    log_action(AuditLog.Action.CONVERSATION, request=request,
               user=conversation.patient if role == 'patient' else actor, conversation=conversation.pk, step='close')


def specialties():
    return Specialty.objects.filter(is_active=True)
