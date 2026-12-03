"""Background scheduling — run by ``python manage.py run_notifications``.

One ``run()`` (idempotent; safe to repeat and to run in two processes):

1. produce — medication (upcoming / dose time / unrecorded / course ending)
   for every profile with active medicines, appointment reminders;
2. cancel obsolete notifications (dose recorded or rescheduled, appointment
   no longer confirmed);
3. deliver due external deliveries (e-mail; push is a placeholder).

Duplicates are impossible by construction: every notification has a
deduplication key that is UNIQUE per recipient in the database. Deliveries
are claimed with a conditional UPDATE (status pending → sending, lock time),
so two workers can never send the same delivery; SQLite serialises writers,
PostgreSQL row locking gives the same guarantee. A worker that crashes leaves
"sending" rows with an expired lock — the next run puts them back (restart
recovery). Failures are retried up to 3 attempts with growing delays, then
recorded as failed with a safe error category (never content).

The development server does NOT run this: schedule the command with cron,
launchd or systemd (see README). A production deployment can move ``run()``
into Celery beat / RQ scheduler tasks without changing the producers.
"""

import datetime
import logging

from django.db.models import F, Q
from django.utils import timezone

from . import channels, producers
from .models import Notification, NotificationDelivery
from .services import access_role, get_settings, preference, user_tz, after_quiet_hours

logger = logging.getLogger(__name__)
LOCK = datetime.timedelta(minutes=5)
BACKOFF = [datetime.timedelta(minutes=2), datetime.timedelta(minutes=10), datetime.timedelta(minutes=30)]


def profiles_with_medicines():
    from django.contrib.auth import get_user_model
    from apps.medicines.models import Medication
    ids = Medication.objects.filter(status=Medication.Status.ACTIVE).values_list('user_id', flat=True).distinct()
    return get_user_model().objects.filter(pk__in=list(ids), is_active=True)


def produce(now=None):
    now = now or timezone.now()
    for profile in profiles_with_medicines():
        producers.medication(profile, now)
    producers.appointment_reminders(now)
    from backend_2.son.models import PlanSna                 # Stage 17.1: optional sleep reminders
    for plan in PlanSna.objects.select_related('user').filter(
            user__is_active=True).exclude(remind_prepare=False, remind_bedtime=False, remind_wake=False,
                                          remind_record=False, remind_weekly=False):
        producers.sleep(plan.user, plan, now)


def produce_for_account(account, now=None):
    """Light refresh when the account opens the center (not a replacement for the scheduler)."""
    from apps.family import services as family
    now = now or timezone.now()
    profiles = [account] + [a.member.profile_user for a in family.accessible(account)
                            if a.role == 'owner' or get_settings(account).family_notifications]
    from apps.medicines.models import Medication
    for profile in profiles:
        if Medication.objects.filter(user=profile, status=Medication.Status.ACTIVE).exists():
            producers.medication(profile, now)


def recover(now):
    """Claims of crashed workers expire and become pending again."""
    return (NotificationDelivery.objects.filter(status=NotificationDelivery.Status.SENDING, locked_until__lt=now)
            .update(status=NotificationDelivery.Status.PENDING, locked_until=None))


def _finish(delivery, status, error='', when=None):
    NotificationDelivery.objects.filter(pk=delivery.pk).update(status=status, error_category=error, locked_until=None,
                                                               delivered_at=when)


def deliver_one(delivery, now):
    """Claim (atomic conditional UPDATE) and send one delivery."""
    claimed = (NotificationDelivery.objects
               .filter(pk=delivery.pk, status=NotificationDelivery.Status.PENDING, scheduled_at__lte=now,
                       attempts__lt=NotificationDelivery.MAX_ATTEMPTS)
               .filter(Q(locked_until__isnull=True) | Q(locked_until__lt=now))
               .update(status=NotificationDelivery.Status.SENDING, locked_until=now + LOCK, attempts=F('attempts') + 1))
    if not claimed:
        return 'skipped'
    delivery.refresh_from_db()
    item = Notification.objects.select_related('recipient', 'profile').get(pk=delivery.notification_id)
    recipient = item.recipient
    E, S = NotificationDelivery.Error, NotificationDelivery.Status
    # Re-check everything at delivery time.
    if item.cancelled_at:
        _finish(delivery, S.CANCELLED, E.OBSOLETE)
        return 'cancelled'
    if item.expires_at and item.expires_at <= now:
        _finish(delivery, S.CANCELLED, E.EXPIRED)
        return 'cancelled'
    if not recipient.is_active or (item.profile_id and access_role(recipient, item.profile) is None):
        _finish(delivery, S.CANCELLED, E.ACCESS)
        return 'cancelled'
    _, email_on, push_on = preference(recipient, item.category)
    if not {'email': email_on, 'push': push_on}[delivery.channel]:
        _finish(delivery, S.CANCELLED, E.PREFERENCE)
        return 'cancelled'
    prefs = get_settings(recipient)
    tz = user_tz(recipient, prefs)
    later = after_quiet_hours(prefs, now, tz)
    if later > now:                                   # quiet hours started meanwhile
        NotificationDelivery.objects.filter(pk=delivery.pk).update(status=S.PENDING, locked_until=None,
                                                                   attempts=F('attempts') - 1, scheduled_at=later)
        return 'deferred'
    try:
        channels.CHANNELS[delivery.channel].send(item, recipient, prefs.show_details_in_external)
    except channels.DeliveryError as exc:
        logger.warning('Notification delivery failed: channel=%s category=%s attempt=%s', delivery.channel,
                       exc.category, delivery.attempts)
        if exc.retry and delivery.attempts < NotificationDelivery.MAX_ATTEMPTS:
            NotificationDelivery.objects.filter(pk=delivery.pk).update(
                status=S.PENDING, locked_until=None, error_category=exc.category,
                scheduled_at=now + BACKOFF[min(delivery.attempts, len(BACKOFF)) - 1])
            return 'retry'
        _finish(delivery, S.FAILED if exc.retry else S.SKIPPED, exc.category)
        return 'failed'
    _finish(delivery, S.SENT, '', now)
    return 'sent'


def deliver(now=None, limit=200):
    now = now or timezone.now()
    recover(now)
    stats = {}
    due = list(NotificationDelivery.objects.filter(status=NotificationDelivery.Status.PENDING, scheduled_at__lte=now)
               .order_by('scheduled_at', 'id')[:limit])
    for delivery in due:
        result = deliver_one(delivery, now)
        stats[result] = stats.get(result, 0) + 1
    return stats


def cleanup(now=None):
    from django.conf import settings
    now = now or timezone.now()
    cutoff = now - datetime.timedelta(days=settings.NOTIFICATIONS_RETENTION_DAYS)
    return Notification.objects.filter(created_at__lt=cutoff).delete()[0]


def run(now=None):
    now = now or timezone.now()
    produce(now)
    announced = producers.due_announcements(now)          # Stage 15: confirmed, scheduled announcements
    cancelled = producers.cancel_obsolete(now)
    stats = deliver(now)
    return {'cancelled': cancelled, 'deliveries': stats, 'removed_old': cleanup(now), 'announcements': announced}
