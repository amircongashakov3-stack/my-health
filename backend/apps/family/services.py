"""Family Health rules. Every function checks permissions itself.

Permission matrix (role of the signed-in account for one family member):

    action                                  owner  editor  caregiver  viewer
    open the medical profile (read)           ✓      ✓        ✓         ✓
    medicines, schedules, record doses        ✓      ✓        ✓         –
    other medical records (BP, Rx, labs…)     ✓      ✓        –         –
    delete medical records                    ✓      –        –         –
    edit the member card                      ✓      ✓        –         –
    archive / restore, invite, manage access  ✓      –        –         –

* For a LINKED adult the adult keeps full control of their own account: nobody
  else is "owner"; others get at most "editor"; only the adult can change or
  revoke their access (every grantee can also leave).
* A relationship grants nothing. Archived members cannot be opened.
"""

import datetime
import re
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.health.models import HealthProfile

from .models import INVITATION_DAYS, FamilyAccess, FamilyInvitation, FamilyMember, hash_token
from django.utils.translation import gettext

User = get_user_model()
Role = FamilyAccess.Role
PROFILE_EMAIL_DOMAIN = 'family-profile.myhealth.invalid'   # reserved TLD: never deliverable

MEDICAL_NAMESPACES = frozenset({'health', 'health_api', 'prescriptions', 'prescriptions_api', 'medicines',
                                'reminders', 'reminders_api', 'reports', 'reports_api', 'alternatives',
                                'alternatives_api',
                                # Stage 10: patient-side appointments, reviews and doctor conversations.
                                'appointments', 'appointments_api',
                                # Stage 11: AI Health Assistant (conversations are about one profile).
                                'assistant', 'assistant_api',
                                # Stage 13: Health Reports & Analytics (read-only statistics and exports).
                                'analytics', 'analytics_api',
                                # Stage 17.1: Sleep & Recovery (diary, plan, recommendations).
                                'sleep', 'sleep_api'})
WRITE_NAMESPACES = {
    Role.OWNER: MEDICAL_NAMESPACES,
    Role.EDITOR: MEDICAL_NAMESPACES,
    Role.CAREGIVER: frozenset({'medicines', 'reminders', 'reminders_api', 'appointments', 'appointments_api',
                               'assistant', 'assistant_api', 'sleep', 'sleep_api'}),
    Role.VIEWER: frozenset(),
}
GRANTABLE_ROLES = (Role.EDITOR, Role.CAREGIVER, Role.VIEWER)


class FamilyError(Exception):
    """A refused family action (message safe to show)."""


class PermissionDenied(FamilyError):
    pass


def is_profile_email(email):
    return (email or '').strip().lower().endswith('@' + PROFILE_EMAIL_DOMAIN)


# ---------------------------------------------------------------- access lookup

def access_for(account, member_id):
    """The account's active access to a non-archived member, or None."""
    if account is None or not getattr(account, 'is_authenticated', False) or account.is_family_profile:
        return None
    try:
        member_id = int(member_id)
    except (TypeError, ValueError):
        return None
    return (FamilyAccess.objects.select_related('member__profile_user', 'member__owner')
            .filter(member_id=member_id, grantee=account, status=FamilyAccess.Status.GRANTED,
                    revoked_at__isnull=True, member__archived_at__isnull=True).first())


def accessible(account, include_archived=False):
    qs = (FamilyAccess.objects.select_related('member__profile_user')
          .filter(grantee=account, status=FamilyAccess.Status.GRANTED, revoked_at__isnull=True))
    if not include_archived:
        qs = qs.filter(member__archived_at__isnull=True)
    return list(qs.order_by('member__full_name'))


def can_write(role, namespace):
    return namespace in WRITE_NAMESPACES.get(role, frozenset())


# Namespaces whose objects are the acting account's OWN content (AI assistant
# conversations are private to their author), not the profile's medical
# records: anyone who may write there may delete what they wrote. The views
# only ever load objects with ``owner == request.account``.
OWN_CONTENT_NAMESPACES = frozenset({'assistant', 'assistant_api'})


def can_delete(role, namespace=None):
    if role == Role.OWNER:
        return True
    return namespace in OWN_CONTENT_NAMESPACES and can_write(role, namespace)


def _owner_access(account, member):
    access = access_for(account, member.pk) if not member.is_archived else \
        FamilyAccess.objects.filter(member=member, grantee=account, status='granted').first()
    if access is None or access.role != Role.OWNER:
        raise PermissionDenied(gettext('Only the owner of this profile can do this.'))
    return access


def can_edit_card(access):
    return access is not None and access.role in (Role.OWNER, Role.EDITOR) and not access.member.is_linked


# ---------------------------------------------------------------- members

def _split_name(full_name):
    parts = full_name.split(None, 1)
    return parts[0][:150], (parts[1] if len(parts) > 1 else '')[:150]


def _validate_member(full_name, date_of_birth, relationship, authority_basis=None):
    full_name = (full_name or '').strip()
    if not full_name or len(full_name) > 150:
        raise ValidationError({'full_name': gettext('Enter a name (up to 150 characters).')})
    if date_of_birth is None:
        raise ValidationError({'date_of_birth': gettext('Enter the date of birth.')})
    if date_of_birth > timezone.localdate():
        raise ValidationError({'date_of_birth': gettext('The date of birth cannot be in the future.')})
    if date_of_birth < datetime.date(1900, 1, 1):
        raise ValidationError({'date_of_birth': gettext('Check the year of birth.')})
    if relationship not in FamilyMember.Relationship.values:
        raise ValidationError({'relationship': gettext('Choose a relationship.')})
    if authority_basis is not None:
        if authority_basis not in (FamilyMember.Authority.PARENT_GUARDIAN, FamilyMember.Authority.LEGAL_REPRESENTATIVE,
                                   FamilyMember.Authority.ADULT_CONSENT):
            raise ValidationError({'authority_basis': gettext('Choose on what basis you manage this profile.')})
        minor = (timezone.localdate() - date_of_birth).days < 18 * 365.2425
        if minor and authority_basis == FamilyMember.Authority.ADULT_CONSENT:
            raise ValidationError({'authority_basis': gettext('For a child, confirm that you are the parent, legal '
                                                      'guardian or legal representative.')})
        if not minor and authority_basis == FamilyMember.Authority.PARENT_GUARDIAN:
            raise ValidationError({'authority_basis': gettext('This person is an adult. Confirm that they agreed, or '
                                                      'that you are their legal representative — or invite them '
                                                      'to link their own account.')})
    return full_name


HEALTH_FIELDS = ('sex', 'blood_type', 'allergies', 'chronic_conditions')


def _save_health(profile_user, data):
    health, _ = HealthProfile.objects.get_or_create(user=profile_user)
    for field in HEALTH_FIELDS:
        if field in data and data[field] is not None:
            value = data[field]
            if field == 'sex' and not value:
                value = HealthProfile.Sex.UNSPECIFIED
            setattr(health, field, value)
    health.full_clean()
    health.save()


def _record_size(profile_user, data, request):
    """Height/weight entered on the card are stored as My Health measurements
    (single source of truth), only when a value is given."""
    from apps.health import services as health_services
    from apps.health.models import Measurement
    for kind, key in ((Measurement.Kind.HEIGHT, 'height_cm'), (Measurement.Kind.WEIGHT, 'weight_kg')):
        value = data.get(key)
        if value in (None, ''):
            continue
        latest = Measurement.objects.filter(user=profile_user, kind=kind).order_by('-measured_at').first()
        if latest is not None and latest.value == value:
            continue
        health_services.create_measurement(profile_user, request=request, kind=kind, value=value,
                                           measured_at=timezone.now(), comment=gettext('Entered on the family member card'))


@transaction.atomic
def create_member(owner, data, request=None, photo=None):
    """A dependent profile managed by ``owner``. Requires the owner's explicit
    declaration of authority (recorded, not verified)."""
    if owner.is_family_profile:
        raise PermissionDenied(gettext('A family profile cannot manage other profiles.'))
    if not data.get('authority_confirmed'):
        raise ValidationError({'authority_confirmed': gettext('Confirm your authority to manage this person\'s health '
                                                      'information.')})
    full_name = _validate_member(data.get('full_name'), data.get('date_of_birth'), data.get('relationship'),
                                 data.get('authority_basis'))
    first, last = _split_name(full_name)
    profile_user = User.objects.create_user(
        email=f'profile-{uuid.uuid4().hex}@{PROFILE_EMAIL_DOMAIN}', password=None, first_name=first,
        last_name=last, birth_date=data['date_of_birth'], timezone=data.get('timezone') or owner.timezone,
        country=owner.country, city=owner.city, language=owner.language)
    profile_user.is_family_profile = True
    profile_user.set_unusable_password()
    profile_user.save()
    member = FamilyMember(owner=owner, profile_user=profile_user, kind=FamilyMember.Kind.DEPENDENT,
                          full_name=full_name, date_of_birth=data['date_of_birth'],
                          relationship=data['relationship'], authority_basis=data['authority_basis'],
                          authority_confirmed_at=timezone.now())
    member.full_clean(exclude=['photo'])
    member.save()
    if photo is not None:
        set_photo(owner, member, photo, request=request, _owner_checked=True)
    FamilyAccess.objects.create(member=member, grantee=owner, role=Role.OWNER, consent_by=owner,
                                granted_by=owner)
    _save_health(profile_user, data)
    _record_size(profile_user, data, request)
    log_action(AuditLog.Action.FAMILY_MEMBER, request=request, user=owner, member=member.pk, step='create',
               basis=member.authority_basis)
    return member


@transaction.atomic
def update_member(account, member, data, request=None):
    access = access_for(account, member.pk)
    if member.is_linked:
        # The adult's own details belong to them; only the label may change.
        if member.owner_id != account.pk:
            raise PermissionDenied(gettext('You cannot change this person\'s details.'))
        if data.get('relationship') not in FamilyMember.Relationship.values:
            raise ValidationError({'relationship': gettext('Choose a relationship.')})
        member.relationship = data['relationship']
        member.save(update_fields=['relationship', 'updated_at'])
        log_action(AuditLog.Action.FAMILY_MEMBER, request=request, user=account, member=member.pk, step='relabel')
        return member
    if not can_edit_card(access):
        raise PermissionDenied(gettext('You cannot edit this profile.'))
    full_name = _validate_member(data.get('full_name'), data.get('date_of_birth'), data.get('relationship'))
    member.full_name, member.date_of_birth, member.relationship = full_name, data['date_of_birth'], data['relationship']
    member.full_clean(exclude=['photo'])
    member.save()
    profile = member.profile_user
    profile.first_name, profile.last_name = _split_name(full_name)
    profile.birth_date = member.date_of_birth
    if data.get('timezone'):
        profile.timezone = data['timezone']
    profile.save()
    _save_health(profile, data)
    _record_size(profile, data, request)
    log_action(AuditLog.Action.FAMILY_MEMBER, request=request, user=account, member=member.pk, step='update')
    return member


def set_photo(account, member, upload, request=None, _owner_checked=False):
    """Re-encoded JPEG (EXIF removed), private storage, served only through an
    access-checked view."""
    if not _owner_checked and not can_edit_card(access_for(account, member.pk)):
        raise PermissionDenied(gettext('You cannot change this photo.'))
    import io

    from django.core.files.base import ContentFile
    from PIL import Image, ImageOps, UnidentifiedImageError

    from apps.prescriptions.validators import check_upload
    checked = check_upload(upload)
    if checked.content_type not in ('image/jpeg', 'image/png', 'image/webp'):
        raise ValidationError({'photo': gettext('Upload a JPG, PNG or WebP image.')})
    try:
        with Image.open(io.BytesIO(checked.content)) as original:
            image = ImageOps.exif_transpose(original).convert('RGB')
    except (UnidentifiedImageError, OSError):
        raise ValidationError({'photo': gettext('The image could not be read.')})
    image.thumbnail((600, 600))
    buffer = io.BytesIO()
    image.save(buffer, 'JPEG', quality=85)
    member.delete_photo()
    member.photo.save('photo.jpg', ContentFile(buffer.getvalue()), save=True)


@transaction.atomic
def archive_member(account, member, request=None):
    if member.is_linked:
        if member.owner_id != account.pk:
            raise PermissionDenied(gettext('Only you can remove this person from your family list.'))
    else:
        _owner_access(account, member)
    member.archived_at = timezone.now()
    member.save(update_fields=['archived_at', 'updated_at'])
    FamilyInvitation.objects.filter(member=member, status=FamilyInvitation.Status.PENDING).update(
        status=FamilyInvitation.Status.CANCELLED, responded_at=timezone.now())
    log_action(AuditLog.Action.FAMILY_MEMBER, request=request, user=account, member=member.pk, step='archive')


@transaction.atomic
def restore_member(account, member, request=None):
    if member.is_linked:
        if member.owner_id != account.pk:
            raise PermissionDenied(gettext('Only you can restore this person.'))
    else:
        _owner_access(account, member)
    member.archived_at = None
    member.save(update_fields=['archived_at', 'updated_at'])
    log_action(AuditLog.Action.FAMILY_MEMBER, request=request, user=account, member=member.pk, step='restore')


def delete_dependent_profiles(owner):
    """On account deletion: dependent profiles owned by this account and their
    medical records are deleted with it (documented). Linked adults' accounts
    are never touched."""
    for member in FamilyMember.objects.filter(owner=owner, kind=FamilyMember.Kind.DEPENDENT).select_related('profile_user'):
        member.delete_photo()
        profile = member.profile_user
        if profile.is_family_profile:
            profile.delete()


# ---------------------------------------------------------------- invitations

def _clean_email(email):
    email = (email or '').strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) or len(email) > 254:
        raise ValidationError({'email': gettext('Enter a valid email address.')})
    if is_profile_email(email):
        raise ValidationError({'email': gettext('Enter the person\'s own email address.')})
    return email


@transaction.atomic
def invite_to_share(account, member, email, role, request=None):
    """Owner offers another person access to a dependent profile. Returns
    (invitation, token) — the plain token exists only in this return value."""
    if member.is_linked:
        raise PermissionDenied(gettext('Only the person can share their own records.'))
    _owner_access(account, member)
    if member.is_archived:
        raise FamilyError(gettext('Restore the profile before sharing it.'))
    email = _clean_email(email)
    if email == account.email.lower():
        raise ValidationError({'email': gettext('This is your own address.')})
    if role not in GRANTABLE_ROLES:
        raise ValidationError({'role': gettext('Choose editor, caregiver or viewer.')})
    return _new_invitation(account, FamilyInvitation.Kind.SHARE_PROFILE, email, role, member=member,
                           relationship='', request=request)


@transaction.atomic
def request_access(account, email, role, relationship, request=None):
    """Ask an adult with their own account for access to THEIR records."""
    if account.is_family_profile:
        raise PermissionDenied(gettext('Not allowed.'))
    email = _clean_email(email)
    if email == account.email.lower():
        raise ValidationError({'email': gettext('This is your own address.')})
    if role not in GRANTABLE_ROLES:
        raise ValidationError({'role': gettext('Choose editor, caregiver or viewer.')})
    if relationship not in FamilyMember.Relationship.values:
        raise ValidationError({'relationship': gettext('Choose a relationship.')})
    return _new_invitation(account, FamilyInvitation.Kind.REQUEST_ACCESS, email, role, member=None,
                           relationship=relationship, request=request)


def _new_invitation(account, kind, email, role, *, member, relationship, request):
    token = FamilyInvitation.new_token()
    invitation = FamilyInvitation.objects.create(
        inviter=account, kind=kind, member=member, recipient_email=email, relationship=relationship,
        requested_role=role, token_hash=hash_token(token),
        expires_at=timezone.now() + datetime.timedelta(days=INVITATION_DAYS))
    log_action(AuditLog.Action.FAMILY_INVITATION, request=request, user=account, invitation=invitation.pk,
               kind=kind, role=role, step='create')
    return invitation, token


def find_invitation(token):
    if not token or len(token) > 200:
        return None
    return FamilyInvitation.objects.select_related('inviter', 'member').filter(token_hash=hash_token(token)).first()


def check_invitation(invitation, account):
    """Raise FamilyError unless ``account`` may answer this invitation now."""
    if invitation is None:
        raise FamilyError(gettext('This invitation link is not valid.'))
    if invitation.status == FamilyInvitation.Status.PENDING and invitation.is_expired:
        FamilyInvitation.objects.filter(pk=invitation.pk, status=FamilyInvitation.Status.PENDING).update(
            status=FamilyInvitation.Status.EXPIRED)
        invitation.status = FamilyInvitation.Status.EXPIRED
    if invitation.status != FamilyInvitation.Status.PENDING:
        raise FamilyError(gettext('This invitation can no longer be used ({lower}).').format(lower=invitation.get_status_display().lower()))
    if account.is_family_profile or account.pk == invitation.inviter_id:
        raise FamilyError(gettext('You cannot answer this invitation.'))
    if account.email.lower() != invitation.recipient_email.lower():
        raise FamilyError(gettext('This invitation was sent to another email address. Sign in with that account.'))
    if invitation.member_id and invitation.member.is_archived:
        raise FamilyError(gettext('This profile is no longer available.'))


def accept_invitation(account, token, request=None):
    invitation = find_invitation(token)
    check_invitation(invitation, account)          # outside the transaction: "expired" is kept
    with transaction.atomic():
        return _accept(account, invitation, request)


def _accept(account, invitation, request):
    # Single use, also under concurrent requests: only one update can win.
    won = FamilyInvitation.objects.filter(pk=invitation.pk, status=FamilyInvitation.Status.PENDING,
                                          expires_at__gt=timezone.now()).update(
        status=FamilyInvitation.Status.ACCEPTED, responded_at=timezone.now(), responded_by=account)
    if not won:
        raise FamilyError(gettext('This invitation can no longer be used.'))
    now = timezone.now()
    if invitation.kind == FamilyInvitation.Kind.SHARE_PROFILE:
        member = invitation.member
        _grant(member, account, invitation.requested_role, consent_by=invitation.inviter,
               granted_by=invitation.inviter, now=now)
    else:
        # The recipient consents to share THEIR OWN records with the inviter.
        member, _ = FamilyMember.objects.get_or_create(
            owner=invitation.inviter, profile_user=account,
            defaults={'kind': FamilyMember.Kind.LINKED, 'full_name': account.display_name[:150],
                      'date_of_birth': account.birth_date or datetime.date(1900, 1, 1),
                      'relationship': invitation.relationship,
                      'authority_basis': FamilyMember.Authority.ACCOUNT_CONSENT, 'authority_confirmed_at': now})
        if member.is_archived:
            member.archived_at = None
            member.save(update_fields=['archived_at', 'updated_at'])
        _grant(member, invitation.inviter, invitation.requested_role, consent_by=account, granted_by=account, now=now)
    log_action(AuditLog.Action.FAMILY_INVITATION, request=request, user=account, invitation=invitation.pk,
               step='accept')
    return member


def _grant(member, grantee, role, *, consent_by, granted_by, now):
    access = FamilyAccess.objects.filter(member=member, grantee=grantee).first()
    if access is not None and access.role == Role.OWNER:
        return access                       # never downgrade or duplicate the owner
    if access is None:
        try:
            with transaction.atomic():
                return FamilyAccess.objects.create(member=member, grantee=grantee, role=role, consent_by=consent_by,
                                                   granted_by=granted_by, granted_at=now)
        except IntegrityError:
            access = FamilyAccess.objects.get(member=member, grantee=grantee)
    access.role, access.status, access.revoked_at, access.revoked_by = role, FamilyAccess.Status.GRANTED, None, None
    access.consent_by, access.granted_by, access.granted_at = consent_by, granted_by, now
    access.save()
    return access


def reject_invitation(account, token, request=None):
    invitation = find_invitation(token)
    check_invitation(invitation, account)
    FamilyInvitation.objects.filter(pk=invitation.pk, status=FamilyInvitation.Status.PENDING).update(
        status=FamilyInvitation.Status.REJECTED, responded_at=timezone.now(), responded_by=account)
    log_action(AuditLog.Action.FAMILY_INVITATION, request=request, user=account, invitation=invitation.pk,
               step='reject')


def cancel_invitation(account, invitation, request=None):
    if invitation.inviter_id != account.pk:
        raise PermissionDenied(gettext('Not your invitation.'))
    if invitation.status != FamilyInvitation.Status.PENDING:
        raise FamilyError(gettext('This invitation is already closed.'))
    FamilyInvitation.objects.filter(pk=invitation.pk, status=FamilyInvitation.Status.PENDING).update(
        status=FamilyInvitation.Status.CANCELLED, responded_at=timezone.now())
    log_action(AuditLog.Action.FAMILY_INVITATION, request=request, user=account, invitation=invitation.pk,
               step='cancel')


def received_invitations(account):
    return (FamilyInvitation.objects.filter(recipient_email__iexact=account.email,
                                            status=FamilyInvitation.Status.PENDING, expires_at__gt=timezone.now())
            .select_related('inviter', 'member'))


# ---------------------------------------------------------------- access management

def can_manage_access(account, access):
    """Who may change/revoke this access row."""
    member = access.member
    if member.is_linked:
        return account.pk == member.profile_user_id           # only the adult themselves
    owner = FamilyAccess.objects.filter(member=member, grantee=account, role=Role.OWNER,
                                        status=FamilyAccess.Status.GRANTED).exists()
    return owner and access.role != Role.OWNER


@transaction.atomic
def revoke_access(account, access, request=None):
    """Immediate: the next request of the grantee is refused."""
    leaving = access.grantee_id == account.pk and access.role != Role.OWNER
    if not leaving and not can_manage_access(account, access):
        raise PermissionDenied(gettext('You cannot change this access.'))
    if access.role == Role.OWNER:
        raise PermissionDenied(gettext('The owner\'s access cannot be revoked. Archive the profile instead.'))
    FamilyAccess.objects.filter(pk=access.pk).update(status=FamilyAccess.Status.REVOKED, revoked_at=timezone.now(),
                                                    revoked_by=account)
    # Stage 11: the former grantee's AI conversations about this person are deleted.
    from apps.ai_assistant.services.assistant import purge_for_revoked_access
    purged = purge_for_revoked_access(access.grantee, access.member.profile_user)
    # Stage 12: notifications about this person disappear from the former grantee at once.
    from apps.notifications import producers as notification_producers
    from apps.notifications.services import revoke_profile_notifications
    revoke_profile_notifications(access.grantee, access.member.profile_user)
    notification_producers.family_access_ended(access)
    notification_producers.assistant_conversations_removed(access.grantee, purged)
    log_action(AuditLog.Action.FAMILY_ACCESS, request=request, user=account, access=access.pk,
               member=access.member_id, step='leave' if leaving else 'revoke')


@transaction.atomic
def change_role(account, access, role, request=None):
    if role not in GRANTABLE_ROLES:
        raise ValidationError({'role': gettext('Choose editor, caregiver or viewer.')})
    if not can_manage_access(account, access) or not access.is_active:
        raise PermissionDenied(gettext('You cannot change this access.'))
    FamilyAccess.objects.filter(pk=access.pk).update(role=role)
    log_action(AuditLog.Action.FAMILY_ACCESS, request=request, user=account, access=access.pk,
               member=access.member_id, step='role', role=role)


def can_export(account, family_profile):
    """Stage 16: may this account export the medical data of the open profile?"""
    if family_profile is None:
        return account is not None and getattr(account, 'is_authenticated', False)   # own records
    access = FamilyAccess.objects.filter(pk=family_profile.access.pk, status=FamilyAccess.Status.GRANTED,
                                         revoked_at__isnull=True, member__archived_at__isnull=True).first()
    return bool(access and (access.role == Role.OWNER or access.can_export))


def set_export_permission(account, access, allowed, request=None):
    if access.role == Role.OWNER:
        raise PermissionDenied(gettext('The owner can always export.'))
    if not can_manage_access(account, access) or not access.is_active:
        raise PermissionDenied(gettext('You cannot change this access.'))
    FamilyAccess.objects.filter(pk=access.pk).update(can_export=bool(allowed))
    log_action(AuditLog.Action.EXPORT_PERMISSION, request=request, user=account, access=access.pk,
               member=access.member_id, allowed=bool(allowed))


def shared_with_me_data(account):
    """Access rows that let OTHER people see THIS account's own records."""
    return (FamilyAccess.objects.select_related('grantee', 'member')
            .filter(member__profile_user=account).exclude(grantee=account).order_by('-granted_at'))


# ---------------------------------------------------------------- overview (read only)

def profile_summary(profile_user, now=None):
    """Recent data of one medical profile — facts only, no scores or risk labels."""
    from apps.health.models import Measurement
    from apps.prescriptions.models import Prescription
    from apps.reminders import services as reminder_services
    from apps.reminders.models import DoseEvent
    from apps.doctors.models import Appointment
    from apps.reports.models import LabReport
    now = now or timezone.now()
    reminder_services.ensure_doses(profile_user, now=now)
    upcoming = list(DoseEvent.objects.filter(user=profile_user, status=DoseEvent.Status.PENDING,
                                             scheduled_for__gte=now - datetime.timedelta(hours=2),
                                             scheduled_for__lte=now + datetime.timedelta(hours=24))
                    .select_related('medication').order_by('scheduled_for')[:6])
    recent = list(DoseEvent.objects.filter(user=profile_user, scheduled_for__lte=now,
                                           scheduled_for__gte=now - datetime.timedelta(days=7))
                  .select_related('medication', 'recorded_by').order_by('-scheduled_for')[:8])
    return {
        'upcoming': upcoming,
        'intake': recent,
        'intake_counts': {'taken': sum(d.status == 'taken' for d in recent),
                          'skipped': sum(d.status == 'skipped' for d in recent),
                          'not_recorded': sum(d.status == 'pending' for d in recent)},
        'blood_pressure': list(Measurement.objects.filter(user=profile_user, kind=Measurement.Kind.BLOOD_PRESSURE)
                               .order_by('-measured_at')[:5]),
        'lab_reports': list(LabReport.objects.filter(user=profile_user, status='confirmed')
                            .order_by('-collected_on', '-created_at')[:3]),
        'prescriptions': list(Prescription.objects.filter(user=profile_user, status='confirmed')
                              .order_by('-issued_on', '-created_at')[:3]),
        'appointments': list(Appointment.objects.filter(patient=profile_user, ends_at__gte=now,
                                                        status__in=['requested', 'confirmed'])
                             .select_related('doctor').order_by('starts_at')[:3]),
    }
