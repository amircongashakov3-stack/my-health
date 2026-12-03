"""Smart Notifications Center — core rules.

Who receives a notification about a medical profile (``recipients_for``)
* the person's own account (when the profile is a real account);
* for a Family Health profile: the OWNER of that profile, and grantees with a
  managing role (editor, caregiver) ONLY if they turned on "family
  notifications". Viewers never. Nobody else in the family is notified
  automatically.
* Access is re-checked when a notification is listed, opened or delivered
  (``can_view``) — a revoked or archived access hides it immediately.

Links are keys of ``LINKS`` (never stored URLs). Producers pass privacy-safe
``preview_*`` text for external channels.
"""

import datetime
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .models import Category, Notification, NotificationDelivery, NotificationPreference, NotificationSettings, Priority
from django.utils.translation import gettext, gettext_lazy

logger = logging.getLogger(__name__)

# key → (url name, number of integer args, opens a MEDICAL page of the profile?)
LINKS = {
    'center': ('notifications:list', 0, False),
    'reminders_today': ('reminders:today', 0, True),
    'reminders_history': ('reminders:history', 0, True),
    'medicines': ('medicines:list', 0, True),
    'inventory': ('medicines:inventory', 0, True),
    'prescription': ('prescriptions:detail', 1, True),
    'prescription_review': ('prescriptions:review', 1, True),
    'lab_report': ('reports:detail', 1, True),
    'lab_review': ('reports:review', 1, True),
    'appointment': ('appointments:detail', 1, True),
    'patient_conversation': ('appointments:conversation', 1, True),
    'provider_home': ('provider:home', 0, False),
    'provider_conversation': ('provider:conversation', 1, False),
    'family': ('family:dashboard', 0, False),
    'family_invitations': ('family:invitations', 0, False),
    'assistant': ('assistant:home', 0, True),
    'sleep': ('sleep:dashboard', 0, True),
    'sleep_record': ('sleep:record_add', 0, True),
    'account_settings': ('accounts:settings', 0, False),
}

# Defaults per category: in-app on; external channels always OFF until the user turns them on.
ESSENTIAL = {Category.SECURITY}
ICONS = {Category.MEDICATION: 'pill', Category.LAB: 'flask', Category.PRESCRIPTION: 'scan',
         Category.APPOINTMENT: 'clock', Category.FAMILY: 'family', Category.MESSAGE: 'mail',
         Category.ASSISTANT: 'chat', Category.SECURITY: 'lock', Category.SYSTEM: 'info'}
MANAGING_ROLES = ('editor', 'caregiver')


class NotificationError(Exception):
    pass


# ------------------------------------------------------------------ settings & preferences

def get_settings(user):
    obj, _ = NotificationSettings.objects.get_or_create(user=user)
    return obj


def user_tz(user, prefs=None):
    name = (prefs.timezone if prefs and prefs.timezone else '') or getattr(user, 'timezone', '') or 'UTC'
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo('UTC')


def preference(user, category):
    """(in_app, email, push) for one category."""
    pref = NotificationPreference.objects.filter(user=user, category=category).first()
    if pref is None:
        return True, False, False
    return (True if category in ESSENTIAL else pref.in_app), pref.email, pref.push


def preferences_table(user):
    rows = {p.category: p for p in NotificationPreference.objects.filter(user=user)}
    out = []
    for value, label in Category.choices:
        p = rows.get(value)
        out.append({'category': value, 'label': label, 'essential': value in ESSENTIAL,
                    'in_app': True if value in ESSENTIAL else (p.in_app if p else True),
                    'email': p.email if p else False, 'push': p.push if p else False})
    return out


def set_preference(user, category, *, in_app=None, email=None, push=None):
    if category not in Category.values:
        raise NotificationError(gettext('Unknown notification category.'))
    pref, _ = NotificationPreference.objects.get_or_create(user=user, category=category)
    if in_app is not None:
        if category in ESSENTIAL and not in_app:
            raise NotificationError(gettext('Account security notifications cannot be turned off in the app.'))
        pref.in_app = bool(in_app)
    if email is not None:
        pref.email = bool(email)
    if push is not None:
        pref.push = bool(push)
    pref.save()
    return pref


def in_quiet_hours(prefs, moment, tz):
    if not prefs.quiet_hours_enabled or prefs.quiet_start is None or prefs.quiet_end is None:
        return False
    local = moment.astimezone(tz).time()
    start, end = prefs.quiet_start, prefs.quiet_end
    return start <= local < end if start < end else (local >= start or local < end)   # may span midnight


def after_quiet_hours(prefs, moment, tz):
    """The first moment at or after ``moment`` outside quiet hours (DST-safe)."""
    if not in_quiet_hours(prefs, moment, tz):
        return moment
    local = moment.astimezone(tz)
    day = local.date()
    for offset in (0, 1):
        candidate_naive = datetime.datetime.combine(day + datetime.timedelta(days=offset), prefs.quiet_end)
        candidate = candidate_naive.replace(tzinfo=tz, fold=0)
        # A wall time inside a DST gap does not exist: move to the next real instant.
        candidate = candidate.astimezone(datetime.timezone.utc).astimezone(tz)
        if candidate > local and not in_quiet_hours(prefs, candidate, tz):
            return candidate.astimezone(datetime.timezone.utc)
    return moment + datetime.timedelta(hours=12)


# ------------------------------------------------------------------ authorisation

def _members_of(profile):
    from apps.family.models import FamilyMember
    return FamilyMember.objects.filter(profile_user=profile, archived_at__isnull=True)


def access_role(account, profile):
    """Role of ``account`` for ``profile`` ('self', 'owner', 'editor', …) or None."""
    if profile is None or account is None:
        return None
    if profile.pk == account.pk:
        return 'self'
    from apps.family import services as family
    for member in _members_of(profile):
        access = family.access_for(account, member.pk)
        if access is not None:
            return access.role
    return None


def can_view(notification, account):
    if notification.recipient_id != account.pk:
        return False
    if notification.profile_id is None:
        return True
    return access_role(account, notification.profile) is not None


def recipients_for(profile):
    """Accounts that receive notifications about ``profile`` (see module doc)."""
    from apps.family.models import FamilyAccess
    out = []
    if not profile.is_family_profile and profile.is_active:
        out.append(profile)
    accesses = (FamilyAccess.objects.select_related('grantee', 'member')
                .filter(member__profile_user=profile, member__archived_at__isnull=True,
                        status=FamilyAccess.Status.GRANTED, revoked_at__isnull=True)
                .exclude(grantee=profile))
    for access in accesses:
        grantee = access.grantee
        if not grantee.is_active or grantee in out:
            continue
        if access.role == 'owner' and profile.is_family_profile:
            out.append(grantee)
        elif access.role in MANAGING_ROLES + ('owner',) and get_settings(grantee).family_notifications:
            out.append(grantee)
    return out


def visible_qs(account, now=None):
    """Notifications the account may see now (authorisation re-checked)."""
    now = now or timezone.now()
    from apps.family import services as family
    allowed_profiles = [account.pk] + [a.member.profile_user_id for a in family.accessible(account)]
    return (Notification.objects.filter(recipient=account, dismissed_at__isnull=True, cancelled_at__isnull=True,
                                        scheduled_for__lte=now)
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .filter(Q(profile__isnull=True) | Q(profile_id__in=allowed_profiles)))


def unread_count(account, now=None):
    return visible_qs(account, now).filter(read_at__isnull=True).count()


# ------------------------------------------------------------------ links

def link_url(notification):
    entry = LINKS.get(notification.link)
    if entry is None:
        return reverse('notifications:list')
    name, nargs, _ = entry
    args = notification.link_args if isinstance(notification.link_args, list) else []
    if len(args) != nargs or not all(isinstance(a, int) and not isinstance(a, bool) and a > 0 for a in args):
        return reverse('notifications:list')
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return reverse('notifications:list')


def opens_medical_page(notification):
    entry = LINKS.get(notification.link)
    return bool(entry and entry[2])


# ------------------------------------------------------------------ publishing

def _rate_limited(recipient, category, now):
    if category in (Category.SECURITY, Category.SYSTEM):
        return False
    recent = Notification.objects.filter(recipient=recipient, category=category,
                                         created_at__gte=now - datetime.timedelta(hours=1)).count()
    return recent >= settings.NOTIFICATIONS_MAX_PER_HOUR


def publish(*, category, kind, dedupe_key, source_module, title='', preview_title='', texts=None, profile=None,
            recipients=None, body='', preview_body='', source_type='', source_id=None, link='center', link_args=None,
            priority=Priority.NORMAL, is_demo=False, scheduled_for=None, expires_at=None, legacy_id=None, now=None):
    """Create the notification once per recipient and event. Returns the list
    of newly created notifications.

    Stage 14: texts are produced in EACH RECIPIENT's interface language —
    either ``texts(recipient)`` (a function returning title/body/preview_title/
    preview_body, called inside that language) or the title/body arguments
    (lazy translations are evaluated in that language). Stored texts are not
    rewritten later."""
    if category not in Category.values or link not in LINKS:
        raise NotificationError(gettext('Invalid category or link.'))
    now = now or timezone.now()
    scheduled_for = scheduled_for or now
    if recipients is None:
        recipients = recipients_for(profile) if profile is not None else []
    created = []
    for recipient in recipients:
        if profile is not None and access_role(recipient, profile) is None:
            continue                                   # never to someone without access
        in_app, email, push = preference(recipient, category)
        if not (in_app or email or push):
            continue
        if _rate_limited(recipient, category, now):
            logger.warning('Notification rate limit reached (category %s)', category)   # no content
            continue
        from apps.core.i18n import override_for
        with override_for(recipient):
            text = texts(recipient) if texts is not None else {
                'title': title, 'body': body, 'preview_title': preview_title, 'preview_body': preview_body}
            text = {k: str(text.get(k) or '') for k in ('title', 'body', 'preview_title', 'preview_body')}
        fields = dict(profile=profile, category=category, kind=kind[:40], priority=priority,
                      title=text['title'][:140], body=text['body'][:400], preview_title=text['preview_title'][:140],
                      preview_body=text['preview_body'][:200],
                      source_module=source_module[:20], source_type=source_type[:30], source_id=source_id,
                      link=link, link_args=list(link_args or []), is_demo=is_demo, scheduled_for=scheduled_for,
                      expires_at=expires_at, legacy_id=legacy_id, dismissed_at=None if in_app else now)
        try:
            with transaction.atomic():
                item, is_new = Notification.objects.get_or_create(recipient=recipient, dedupe_key=dedupe_key[:120],
                                                                  defaults=fields)
        except IntegrityError:                        # created concurrently by another worker
            continue
        if not is_new:
            continue
        created.append(item)
        _plan_deliveries(item, recipient, email, push)
    return created


def _plan_deliveries(item, recipient, email, push):
    from . import channels
    prefs = get_settings(recipient)
    tz = user_tz(recipient, prefs)
    when = after_quiet_hours(prefs, item.scheduled_for, tz)
    rows = []
    if email:
        rows.append(NotificationDelivery(notification=item, channel=NotificationDelivery.Channel.EMAIL,
                                         scheduled_at=when))
    if push:
        available = channels.CHANNELS['push'].available()
        rows.append(NotificationDelivery(
            notification=item, channel=NotificationDelivery.Channel.PUSH, scheduled_at=when,
            status=NotificationDelivery.Status.PENDING if available else NotificationDelivery.Status.SKIPPED,
            error_category='' if available else NotificationDelivery.Error.NOT_CONFIGURED))
    NotificationDelivery.objects.bulk_create(rows, ignore_conflicts=True)


def cancel(qs, reason=NotificationDelivery.Error.OBSOLETE, now=None):
    """Obsolete notifications disappear and their pending deliveries stop."""
    now = now or timezone.now()
    ids = list(qs.filter(cancelled_at__isnull=True).values_list('pk', flat=True))
    if ids:
        Notification.objects.filter(pk__in=ids).update(cancelled_at=now)
        NotificationDelivery.objects.filter(notification_id__in=ids, status__in=['pending', 'sending']).update(
            status=NotificationDelivery.Status.CANCELLED, error_category=reason, locked_until=None)
    return len(ids)


def revoke_profile_notifications(grantee, profile_user):
    """Family access ended: notifications about that person are removed from
    the former grantee (they may contain that person's medical information)."""
    return Notification.objects.filter(recipient=grantee, profile=profile_user).delete()[0]


# ------------------------------------------------------------------ user actions

def mark_read(notification, read=True, now=None):
    notification.read_at = (now or timezone.now()) if read else None
    notification.save(update_fields=['read_at'])
    if read and notification.legacy_id:
        from apps.reminders.models import Notification as Legacy
        Legacy.objects.filter(pk=notification.legacy_id, read_at__isnull=True).update(read_at=notification.read_at)


def mark_all_read(account, category=None, now=None):
    now = now or timezone.now()
    qs = visible_qs(account, now).filter(read_at__isnull=True)
    if category:
        qs = qs.filter(category=category)
    legacy = [i for i in qs.values_list('legacy_id', flat=True) if i]
    count = qs.update(read_at=now)
    if legacy:
        from apps.reminders.models import Notification as Legacy
        Legacy.objects.filter(pk__in=legacy, read_at__isnull=True).update(read_at=now)
    return count


def dismiss(notification, now=None):
    now = now or timezone.now()
    notification.dismissed_at = now
    notification.read_at = notification.read_at or now
    notification.save(update_fields=['dismissed_at', 'read_at'])
    NotificationDelivery.objects.filter(notification=notification, status='pending').update(
        status=NotificationDelivery.Status.CANCELLED, error_category=NotificationDelivery.Error.OBSOLETE)


def sync_legacy_read(legacy_ids, now=None):
    """Stage 5 pages marked medication notifications read → mirror it."""
    if legacy_ids:
        Notification.objects.filter(legacy_id__in=list(legacy_ids), read_at__isnull=True).update(
            read_at=now or timezone.now())


def serialize(n, account=None):
    return {'id': n.pk, 'category': n.category, 'category_label': n.get_category_display(), 'kind': n.kind,
            'priority': n.priority, 'title': n.title, 'body': n.body, 'is_demo': n.is_demo,
            'profile': ({'id': n.profile_id, 'name': n.profile.display_name, 'own': n.profile_id == account.pk}
                        if n.profile_id and account else None),
            'url': reverse('notifications:open', args=[n.pk]), 'target': link_url(n),
            'read': n.read_at is not None, 'created_at': n.scheduled_for, 'read_at': n.read_at}


# ------------------------------------------------------------------ previews outside the app (Stage 13)
#
# Browser pop-ups (also on the lock screen), e-mail and future push show only
# generic text unless the account opted in ("show details outside the app").
# Never medicine names, lab values, diagnoses or family member names.

GENERIC_PREVIEW = {
    'dose_due': gettext_lazy('You have a medication reminder.'),
    'low_stock': gettext_lazy('You have a medication stock reminder.'),
    'course_completed': gettext_lazy('A medication schedule has finished.'),
}
GENERIC_BODY = gettext_lazy('Open MY HEALTH for details.')


def details_allowed(account):
    return bool(account and account.is_authenticated and get_settings(account).show_details_in_external)


def browser_preview(item, details=False):
    """Text for a browser notification built from a Stage 5 reminder row (dict)."""
    if details:
        return item
    item = dict(item)
    item['title'] = str(GENERIC_PREVIEW.get(item.get('kind'), gettext_lazy('You have a MY HEALTH notification.')))
    item['body'] = str(GENERIC_BODY)
    return item
