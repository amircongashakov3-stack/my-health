"""Administrative operations. Every function re-checks the actor's capability server-side,
writes a metadata-only audit record and never reads or returns medical content."""

import datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import rbac
from .models import DirectoryReport, FeatureFlag, SupportTicket, TicketMessage

User = get_user_model()
A = AuditLog.Action

ADMIN_ACTIONS_PER_MINUTE = 30
REAUTH_FAILURES_PER_15_MIN = 5
REASON_MAX = 500


class AdminError(Exception):
    pass


# ---------------------------------------------------------------- guards
def require(actor, cap, request=None):
    if not rbac.has_cap(actor, cap):
        if actor is not None and getattr(actor, 'is_authenticated', False):
            log_action(A.ADMIN_DENIED, request=request, user=actor, capability=cap)
        raise PermissionDenied(gettext('You do not have permission for this administrative action.'))


def clean_reason(reason, required=True):
    reason = ' '.join((reason or '').split())[:REASON_MAX]
    if required and len(reason) < 5:
        raise ValidationError({'reason': gettext('Give a reason (at least 5 characters).')})
    return reason


def rate_limit(actor):
    since = timezone.now() - datetime.timedelta(minutes=1)
    admin_actions = [A.ROLE_CHANGE, A.ACCOUNT_STATUS, A.SESSIONS_REVOKED, A.MODERATION, A.DIRECTORY_CHANGE,
                     A.CONFIG_CHANGE, A.ANNOUNCEMENT, A.SUPPORT_TICKET, A.ADMIN_EXPORT, A.NOTIFICATION_RETRY,
                     A.VERIFICATION, A.PROVIDER]
    if AuditLog.objects.filter(user=actor, action__in=admin_actions, created_at__gte=since).count() \
            >= ADMIN_ACTIONS_PER_MINUTE:
        raise AdminError(gettext('Too many administrative actions in a short time. Wait a minute and try again.'))


def confirm_password(actor, password, request=None):
    """Recent re-authentication for sensitive actions: the actor types their own password."""
    since = timezone.now() - datetime.timedelta(minutes=15)
    failures = AuditLog.objects.filter(user=actor, action=A.ADMIN_DENIED, metadata__reason='reauth',
                                       created_at__gte=since).count()
    if failures >= REAUTH_FAILURES_PER_15_MIN:
        raise AdminError(gettext('Too many wrong passwords. Wait 15 minutes and try again.'))
    if not password or not actor.check_password(password):
        log_action(A.ADMIN_DENIED, request=request, user=actor, reason='reauth')
        raise ValidationError({'password': gettext('Your password is not correct.')})


def admin_accounts():
    """People (not family profiles) — the only accounts administrators manage."""
    return User.objects.filter(is_family_profile=False)


def _active_superusers():
    return User.objects.filter(is_superuser=True, is_active=True, is_family_profile=False)


def _is_provider(user):
    from apps.doctors.services import provider_doctor
    return provider_doctor(user) is not None


# ---------------------------------------------------------------- sessions and status
def revoke_sessions(target):
    """Delete every server-side session of ``target``. Returns the number removed."""
    removed = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        try:
            data = session.get_decoded()
        except Exception:                        # corrupted session: leave it
            continue
        if str(data.get('_auth_user_id')) == str(target.pk):
            session.delete()
            removed += 1
    return removed


def _guard_target(actor, target):
    if target.is_family_profile:
        raise AdminError(gettext('Family profiles are managed by their owners, not by administrators.'))
    if target.pk == actor.pk:
        raise AdminError(gettext('You cannot change your own account here.'))
    if target.is_superuser and not actor.is_superuser:
        raise PermissionDenied(gettext('Only a Super Admin can change a Super Admin account.'))


def suspend(actor, target, reason, password, request=None):
    # checks (and their audit records of refusals) happen outside the transaction
    require(actor, 'manage_users', request)
    _guard_target(actor, target)
    reason = clean_reason(reason)
    confirm_password(actor, password, request)
    rate_limit(actor)
    with transaction.atomic():
        target = User.objects.select_for_update().get(pk=target.pk)
        if not target.is_active:
            raise AdminError(gettext('This account is already suspended.'))
        if target.is_superuser and _active_superusers().count() <= 1:
            raise AdminError(gettext('The last active Super Admin cannot be suspended.'))
        User.objects.filter(pk=target.pk).update(is_active=False)
    removed = revoke_sessions(target)
    log_action(A.ACCOUNT_STATUS, request=request, user=actor, target=target.pk, step='suspend', reason=reason,
               sessions_removed=removed)
    return removed


def reactivate(actor, target, reason, password, request=None):
    require(actor, 'manage_users', request)
    _guard_target(actor, target)
    reason = clean_reason(reason)
    confirm_password(actor, password, request)
    rate_limit(actor)
    target = User.objects.get(pk=target.pk)
    if target.is_active:
        raise AdminError(gettext('This account is already active.'))
    User.objects.filter(pk=target.pk).update(is_active=True)
    log_action(A.ACCOUNT_STATUS, request=request, user=actor, target=target.pk, step='reactivate', reason=reason)


def revoke_user_sessions(actor, target, reason, request=None):
    require(actor, 'manage_users', request)
    _guard_target(actor, target)
    reason = clean_reason(reason)
    rate_limit(actor)
    removed = revoke_sessions(target)
    log_action(A.SESSIONS_REVOKED, request=request, user=actor, target=target.pk, reason=reason, removed=removed)
    return removed


# ---------------------------------------------------------------- roles
def assignable_roles(actor):
    """Roles the actor may grant or remove: never more than the actor has; Administrator and
    Super Admin only by a Super Admin."""
    if not rbac.has_cap(actor, 'manage_roles'):
        return []
    mine = rbac.caps(actor)
    return [r for r, (_, caps) in rbac.ROLES.items()
            if (actor.is_superuser or (r not in rbac.SUPERUSER_ONLY and set(caps) <= mine))]


def set_roles(actor, target, roles, reason, password, request=None):
    """Replace the target's administrative roles with ``roles`` (only roles the actor may manage)."""
    require(actor, 'manage_roles', request)
    _guard_target(actor, target)
    reason = clean_reason(reason)
    rate_limit(actor)
    roles = set(roles)
    unknown = roles - set(rbac.ROLES)
    if unknown:
        raise ValidationError({'roles': gettext('Unknown role.')})
    confirm_password(actor, password, request)
    allowed = set(assignable_roles(actor))
    current = set(rbac.roles_of(target))
    if (roles ^ current) - allowed:            # anything added OR removed must be manageable by the actor
        raise PermissionDenied(gettext('You cannot grant or remove one of these roles.'))
    if roles and _is_provider(target):
        raise AdminError(gettext('Provider accounts cannot hold administrative roles. Use a separate account.'))
    rbac.sync_groups()
    with transaction.atomic():
        target = User.objects.select_for_update().get(pk=target.pk)
        if rbac.SUPER_ADMIN in current and rbac.SUPER_ADMIN not in roles and _active_superusers().count() <= 1:
            raise AdminError(gettext('The last active Super Admin cannot lose this role.'))
        for role in rbac.ROLES:
            if role == rbac.SUPER_ADMIN:
                continue
            group = Group.objects.get(name=rbac.group_name(role))
            (target.groups.add if role in roles else target.groups.remove)(group)
        if (rbac.SUPER_ADMIN in roles) != target.is_superuser:
            superuser = rbac.SUPER_ADMIN in roles
            User.objects.filter(pk=target.pk).update(is_superuser=superuser, is_staff=superuser)
    log_action(A.ROLE_CHANGE, request=request, user=actor, target=target.pk, added=sorted(roles - current),
               removed=sorted(current - roles), reason=reason)


# ---------------------------------------------------------------- feature flags
# Optional modules only. Authentication, authorization, consent, medical safety and audit
# logging can never be switched off. Disabling a module hides it; no data is deleted.
FLAGS = {
    'ai_assistant': (('/app/assistant/', '/api/v1/assistant/'), gettext_lazy('AI Health Assistant')),
    'pharmacy_finder': (('/app/pharmacies/', '/api/v1/pharmacies/'), gettext_lazy('Pharmacy Finder')),
    'medicine_alternatives': (('/app/alternatives/', '/api/v1/alternatives/'), gettext_lazy('Medicine Alternatives')),
    'doctors_directory': (('/app/doctors/', '/app/clinics/', '/api/v1/doctors/', '/api/v1/clinics/'),
                          gettext_lazy('Doctors & Clinics directory')),
    'support_tickets': (('/app/support/', '/api/v1/support/'), gettext_lazy('Support tickets (new requests)')),
}


def flag_enabled(key):
    if key not in FLAGS:
        return True
    row = FeatureFlag.objects.filter(key=key).only('enabled').first()
    return True if row is None else row.enabled


def disabled_flag_for_path(path):
    rows = dict(FeatureFlag.objects.filter(enabled=False).values_list('key', 'enabled'))
    for key in rows:
        prefixes = FLAGS.get(key, ((), ''))[0]
        if any(path.startswith(p) for p in prefixes):
            return key
    return None


def set_flag(actor, key, enabled, reason, password, request=None):
    require(actor, 'manage_feature_flags', request)
    if key not in FLAGS:
        raise ValidationError({'key': gettext('Unknown feature flag.')})
    reason = clean_reason(reason)
    confirm_password(actor, password, request)
    rate_limit(actor)
    FeatureFlag.objects.update_or_create(key=key, defaults={'enabled': bool(enabled), 'updated_by': actor})
    log_action(A.CONFIG_CHANGE, request=request, user=actor, flag=key, enabled=bool(enabled), reason=reason)


# ---------------------------------------------------------------- support tickets
def ticket_visible_to(user, ticket):
    return ticket.requester_id == user.pk or rbac.has_cap(user, 'handle_tickets')


def create_ticket(user, category, subject, message, request=None):
    if not flag_enabled('support_tickets'):
        raise AdminError(gettext('New support requests are temporarily disabled.'))
    if user.is_family_profile:
        raise PermissionDenied(gettext('Open support requests from your own account.'))
    since = timezone.now() - datetime.timedelta(days=1)
    if SupportTicket.objects.filter(requester=user, created_at__gte=since).count() >= 5:
        raise AdminError(gettext('You opened too many support requests today. Please try again tomorrow.'))
    subject, message = (subject or '').strip()[:140], (message or '').strip()[:4000]
    if category not in SupportTicket.Category.values or not subject or not message:
        raise ValidationError(gettext('Choose a category and write a subject and a message.'))
    ticket = SupportTicket.objects.create(requester=user, category=category, subject=subject, message=message)
    log_action(A.SUPPORT_TICKET, request=request, user=user, ticket=ticket.reference, step='create')
    return ticket


def reply(user, ticket, body, *, internal=False, request=None):
    body = (body or '').strip()[:4000]
    if not body:
        raise ValidationError({'body': gettext('Write a message.')})
    staff = rbac.has_cap(user, 'handle_tickets') and ticket.requester_id != user.pk
    if not staff:
        if ticket.requester_id != user.pk:
            raise PermissionDenied(gettext('Not your support request.'))
        if internal:
            raise PermissionDenied(gettext('Only support staff can write internal notes.'))
        if ticket.status == SupportTicket.Status.CLOSED:
            raise AdminError(gettext('This support request is closed. Open a new one if you need more help.'))
    msg = TicketMessage.objects.create(ticket=ticket, author=user, from_staff=staff, is_internal=bool(internal and staff),
                                       body=body)
    new_status = ticket.status
    if staff and not internal and ticket.status in (SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS):
        new_status = SupportTicket.Status.WAITING
    elif not staff and ticket.status in (SupportTicket.Status.WAITING, SupportTicket.Status.RESOLVED):
        new_status = SupportTicket.Status.OPEN
    SupportTicket.objects.filter(pk=ticket.pk).update(status=new_status, updated_at=timezone.now())
    log_action(A.SUPPORT_TICKET, request=request, user=user, ticket=ticket.reference,
               step='internal_note' if msg.is_internal else 'reply')
    return msg


TICKET_TRANSITIONS = {
    'open': {'in_progress', 'waiting_user', 'resolved', 'closed'},
    'in_progress': {'waiting_user', 'resolved', 'closed', 'open'},
    'waiting_user': {'in_progress', 'resolved', 'closed', 'open'},
    'resolved': {'closed', 'open'},
    'closed': {'open'},
}


def update_ticket(actor, ticket, *, status=None, priority=None, assignee=None, request=None):
    require(actor, 'handle_tickets', request)
    if ticket.requester_id == actor.pk:
        raise PermissionDenied(gettext('You cannot handle your own support request.'))
    changes = {}
    if status and status != ticket.status:
        if status not in TICKET_TRANSITIONS.get(ticket.status, set()):
            raise ValidationError({'status': gettext('This status change is not allowed.')})
        changes['status'] = status
        changes['closed_at'] = timezone.now() if status == SupportTicket.Status.CLOSED else None
    if priority and priority != ticket.priority:
        if priority not in SupportTicket.Priority.values:
            raise ValidationError({'priority': gettext('Unknown priority.')})
        changes['priority'] = priority
    if assignee is not None:
        if assignee and not rbac.has_cap(assignee, 'handle_tickets'):
            raise ValidationError({'assigned_to': gettext('Tickets can be assigned only to support staff.')})
        changes['assigned_to'] = assignee or None
    if changes:
        changes['updated_at'] = timezone.now()
        SupportTicket.objects.filter(pk=ticket.pk).update(**changes)
        log_action(A.SUPPORT_TICKET, request=request, user=actor, ticket=ticket.reference, step='update',
                   fields=sorted(k for k in changes if k not in ('updated_at', 'closed_at')))


# ---------------------------------------------------------------- moderation and providers
def moderate_review(actor, review, decision, reason, request=None):
    """decision: publish | reject (hide) — the review text itself is never edited."""
    from apps.doctors import services as doctors
    require(actor, 'moderate_content', request)
    reason = clean_reason(reason)
    rate_limit(actor)
    if decision not in ('publish', 'reject'):
        raise ValidationError({'decision': gettext('Unknown decision.')})
    if review.patient_id == actor.pk:
        raise PermissionDenied(gettext('You cannot moderate your own review.'))
    doctors.moderate_review(actor, review, decision == 'publish', request=request)
    log_action(A.MODERATION, request=request, user=actor, review=review.pk, decision=decision, reason=reason)


def decide_application(actor, application, decision, reason, request=None):
    """Provider applications: under_review | approve | reject | suspend | expire.
    Approval gives provider ACCESS only — never 'verified' (a separate, documented step)."""
    from apps.doctors import services as doctors
    from apps.doctors.models import ProviderApplication as PA
    require(actor, 'manage_providers', request)
    reason = clean_reason(reason)
    rate_limit(actor)
    if application.user_id == actor.pk:
        raise PermissionDenied(gettext('You cannot decide your own application.'))
    allowed = {
        'under_review': {PA.Status.PENDING},
        'approve': {PA.Status.PENDING, PA.Status.UNDER_REVIEW},
        'reject': {PA.Status.PENDING, PA.Status.UNDER_REVIEW},
        'suspend': {PA.Status.APPROVED},
        'reinstate': {PA.Status.SUSPENDED},
        'expire': {PA.Status.PENDING, PA.Status.UNDER_REVIEW},
    }
    if decision not in allowed:
        raise ValidationError({'decision': gettext('Unknown decision.')})
    if application.status not in allowed[decision]:
        raise AdminError(gettext('This decision is not possible in the current state.'))
    now = timezone.now()
    if decision in ('approve', 'reject'):
        if application.status == PA.Status.UNDER_REVIEW:     # the existing services expect "pending"
            PA.objects.filter(pk=application.pk).update(status=PA.Status.PENDING)
            application.status = PA.Status.PENDING
        (doctors.approve_application if decision == 'approve' else doctors.reject_application)(
            actor, application, request=request)
    else:
        status = {'under_review': PA.Status.UNDER_REVIEW, 'suspend': PA.Status.SUSPENDED,
                  'reinstate': PA.Status.APPROVED, 'expire': PA.Status.EXPIRED}[decision]
        PA.objects.filter(pk=application.pk).update(status=status, reviewed_by=actor, reviewed_at=now)
    PA.objects.filter(pk=application.pk).update(decision_reason=reason)
    log_action(A.PROVIDER, request=request, user=actor, application=application.pk, step=decision, reason=reason)


def set_verification(actor, target, verify, method, reference, reason, request=None):
    from apps.doctors import services as doctors
    from apps.doctors.models import Doctor
    require(actor, 'manage_providers', request)
    reason = clean_reason(reason)
    rate_limit(actor)
    kw = {'doctor': target} if isinstance(target, Doctor) else {'clinic': target}
    if verify:
        doctors.verify(actor, method=method, reference=reference, request=request, **kw)
    else:
        doctors.revoke_verification(actor, request=request, **kw)
    log_action(A.VERIFICATION, request=request, user=actor, reason=reason, step='verify' if verify else 'revoke',
               **{k: v.pk for k, v in kw.items()})


def set_visibility(actor, obj, visible, reason, cap, request=None):
    """Hide/show a directory entry (doctor, clinic, pharmacy, specialty). Nothing is deleted."""
    require(actor, cap, request)
    reason = clean_reason(reason)
    rate_limit(actor)
    type(obj).objects.filter(pk=obj.pk).update(is_active=bool(visible))
    log_action(A.DIRECTORY_CHANGE, request=request, user=actor, model=obj._meta.label_lower, object=obj.pk,
               visible=bool(visible), reason=reason)


def handle_report(actor, report, status, resolution, request=None):
    cap = 'manage_providers' if report.target_type in ('doctor', 'clinic') else 'manage_directory'
    require(actor, cap, request)
    if status not in (DirectoryReport.Status.FIXED, DirectoryReport.Status.DISMISSED):
        raise ValidationError({'status': gettext('Unknown decision.')})
    resolution = clean_reason(resolution)
    rate_limit(actor)
    DirectoryReport.objects.filter(pk=report.pk).update(status=status, resolution=resolution, handled_by=actor,
                                                        handled_at=timezone.now())
    log_action(A.MODERATION, request=request, user=actor, directory_report=report.pk, decision=status,
               reason=resolution)


def report_directory(user, target_type, target_id, reason, request=None):
    if target_type not in DirectoryReport.Target.values:
        raise ValidationError({'target_type': gettext('Unknown target.')})
    reason = ' '.join((reason or '').split())
    if not 5 <= len(reason) <= 500:
        raise ValidationError({'reason': gettext('Describe what is wrong (5–500 characters).')})
    since = timezone.now() - datetime.timedelta(days=1)
    if DirectoryReport.objects.filter(reporter=user, created_at__gte=since).count() >= 10:
        raise AdminError(gettext('Too many reports today.'))
    return DirectoryReport.objects.create(target_type=target_type, target_id=int(target_id), reporter=user,
                                          reason=reason)


def set_product_status(actor, product, status, source_reference, reason, request=None):
    """Catalog: a medically significant change requires a source reference; prescriptions and
    medications of patients are never changed (they keep their own copied text)."""
    from apps.alternatives.models import MedicineProduct
    require(actor, 'manage_catalog', request)
    if status not in MedicineProduct.Status.values:
        raise ValidationError({'status': gettext('Unknown status.')})
    source_reference = ' '.join((source_reference or '').split())[:200]
    if len(source_reference) < 3:
        raise ValidationError({'source_reference': gettext('Give the source of this change (registry entry, '
                                                           'document or URL).')})
    reason = clean_reason(reason)
    rate_limit(actor)
    MedicineProduct.objects.filter(pk=product.pk).update(status=status)
    log_action(A.DIRECTORY_CHANGE, request=request, user=actor, model='alternatives.medicineproduct',
               object=product.pk, status=status, source_reference=source_reference, reason=reason,
               review='pending_medical_review')


def set_geo_active(actor, obj, active, reason, request=None):
    """Countries/cities are deactivated, never deleted; users keep their saved location."""
    require(actor, 'manage_geography', request)
    reason = clean_reason(reason)
    rate_limit(actor)
    type(obj).objects.filter(pk=obj.pk).update(is_active=bool(active))
    log_action(A.DIRECTORY_CHANGE, request=request, user=actor, model=obj._meta.label_lower, object=obj.pk,
               active=bool(active), reason=reason)


def set_city_timezone(actor, city, tz, reason, request=None):
    from apps.accounts.validators import validate_timezone
    require(actor, 'manage_geography', request)
    validate_timezone(tz)
    reason = clean_reason(reason)
    rate_limit(actor)
    type(city).objects.filter(pk=city.pk).update(timezone=tz)
    log_action(A.DIRECTORY_CHANGE, request=request, user=actor, model='accounts.city', object=city.pk,
               fields=['timezone'], reason=reason)


# ---------------------------------------------------------------- notifications
def retry_failed_deliveries(actor, reason, request=None):
    """Safe and idempotent: only FAILED deliveries with a temporary (transport) error, whose
    notification has not expired, go back to "pending". The scheduler then re-checks the
    recipient's preferences and access before sending (e-mail stays mocked/disabled)."""
    from apps.notifications.models import NotificationDelivery as D
    require(actor, 'retry_notifications', request)
    reason = clean_reason(reason)
    rate_limit(actor)
    now = timezone.now()
    qs = D.objects.filter(status=D.Status.FAILED, error_category=D.Error.TRANSPORT).exclude(
        notification__expires_at__lt=now)
    count = qs.update(status=D.Status.PENDING, scheduled_at=now, locked_until=None)
    log_action(A.NOTIFICATION_RETRY, request=request, user=actor, count=count, reason=reason)
    return count


def publish_announcement(actor, item, password, request=None):
    from apps.notifications import producers
    require(actor, 'manage_announcements', request)
    confirm_password(actor, password, request)
    rate_limit(actor)
    if item.published_at:
        raise AdminError(gettext('This announcement is already published.'))
    if item.expires_at and item.expires_at <= timezone.now():
        raise AdminError(gettext('This announcement has already expired.'))
    type(item).objects.filter(pk=item.pk).update(approved_at=timezone.now())
    if item.publish_at and item.publish_at > timezone.now():
        log_action(A.ANNOUNCEMENT, request=request, user=actor, announcement=item.pk, step='scheduled')
        return None                                          # the scheduler run publishes it at publish_at
    count = producers.announcement(item)
    log_action(A.ANNOUNCEMENT, request=request, user=actor, announcement=item.pk, step='publish', recipients=count)
    return count
