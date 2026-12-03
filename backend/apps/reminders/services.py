"""Dose generation, intake records and notifications.

Time rules:
* Schedules hold a *local* time. A dose's moment is computed in the user's
  current time zone and stored in UTC.
* A local time that does not exist (spring-forward gap) moves forward by the
  gap, e.g. 02:30 → 03:30. An ambiguous time (fall-back) uses the first
  occurrence. Either way exactly one dose exists per schedule and day.
* Untouched future doses follow changes to the schedule or the time zone.

Safety rules: nothing is ever recorded as taken automatically, a dose is
only deducted from stock once, and a missed dose never produces advice.
"""

import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.medicines import services as medicine_services
from apps.medicines.models import Medication

from .models import DUE_WINDOW, DoseEvent, Notification, Schedule
from django.utils.translation import gettext
from apps.core.i18n import ldate

BACKFILL_DAYS = 30          # history shows unrecorded doses for up to 30 days back
SNOOZE_CHOICES = (10, 15, 30, 60)
MAX_SNOOZES = 6
UTC = datetime.timezone.utc


class DoseActionError(ValueError):
    pass


# ------------------------------------------------------------------ time

def user_tz(user):
    try:
        return ZoneInfo(user.timezone or 'UTC')
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo('UTC')


def local_today(user, now=None):
    return (now or timezone.now()).astimezone(user_tz(user)).date()


def local_moment(day, time_of_day, tz):
    """The UTC instant of a local wall-clock time on a given day."""
    naive = datetime.datetime.combine(day, time_of_day)
    aware = naive.replace(tzinfo=tz, fold=0)
    as_utc = aware.astimezone(UTC)
    # A wall time inside a DST gap does not round-trip; zoneinfo then resolves
    # it with the pre-transition offset, which lands after the gap. Keep that.
    return as_utc


# ------------------------------------------------------------------ generation

def _window(user, now):
    today = local_today(user, now)
    return today - datetime.timedelta(days=BACKFILL_DAYS), today + datetime.timedelta(days=1)


def auto_complete_finished(user, now=None):
    """A course whose end date has passed is completed (the user set that date)."""
    now = now or timezone.now()
    today = local_today(user, now)
    finished = Medication.objects.filter(user=user, status=Medication.Status.ACTIVE,
                                         end_date__lt=today)
    done = []
    for medication in finished:
        medicine_services.set_status(medication, Medication.Status.COMPLETED, now=now)
        _notify(user, f'course:{medication.pk}:{medication.end_date}',
                Notification.Kind.COURSE_COMPLETED,
                gettext('{display_name}: course finished').format(display_name=medication.display_name),
                gettext('The end date you set ({end_date}) has passed.').format(end_date=ldate(medication.end_date)),
                reverse('medicines:detail', args=[medication.pk]), medication=medication)
        done.append(medication)
    return done


def ensure_doses(user, now=None):
    """Create missing doses for the last BACKFILL_DAYS up to tomorrow, and keep
    untouched future doses in line with the current schedule and time zone.
    Safe to call on every request: it never duplicates a dose."""
    now = now or timezone.now()
    auto_complete_finished(user, now)
    tz = user_tz(user)
    start, end = _window(user, now)
    schedules = (Schedule.objects.filter(medication__user=user)
                 .select_related('medication'))
    existing = {(d.schedule_id, d.local_date): d for d in
                DoseEvent.objects.filter(user=user, schedule__isnull=False,
                                         local_date__gte=start, local_date__lte=end)}
    wanted = set()
    to_create = []
    for schedule in schedules:
        medication = schedule.medication
        earliest = max(schedule.created_at, medication.doses_from)
        day = max(start, medication.start_date)
        last = end if medication.end_date is None else min(end, medication.end_date)
        while day <= last:
            if medication.is_running_on(day) and schedule.runs_on(day):
                moment = local_moment(day, schedule.time_of_day, tz)
                if moment >= earliest.replace(second=0, microsecond=0):
                    key = (schedule.pk, day)
                    wanted.add(key)
                    dose = existing.get(key)
                    if dose is None:
                        to_create.append(DoseEvent(
                            user=user, medication=medication, schedule=schedule, local_date=day,
                            scheduled_for=moment, dose_amount=schedule.dose_amount))
                    elif _untouched_future(dose, now) and (
                            dose.scheduled_for != moment or dose.dose_amount != schedule.dose_amount):
                        dose.scheduled_for = moment
                        dose.dose_amount = schedule.dose_amount
                        dose.save(update_fields=['scheduled_for', 'dose_amount', 'updated_at'])
            day += datetime.timedelta(days=1)
    if to_create:
        # ignore_conflicts: two simultaneous requests can never create a duplicate.
        DoseEvent.objects.bulk_create(to_create, ignore_conflicts=True)
    # Untouched future doses that no schedule wants any more (time/day changed, paused…)
    stale = [d.pk for key, d in existing.items() if key not in wanted and _untouched_future(d, now)]
    if stale:
        DoseEvent.objects.filter(pk__in=stale).delete()


def _untouched_future(dose, now):
    return (dose.status == DoseEvent.Status.PENDING and dose.snooze_count == 0
            and dose.scheduled_for > now)


def drop_future_untouched_doses(medication, now=None):
    now = now or timezone.now()
    DoseEvent.objects.filter(medication=medication, status=DoseEvent.Status.PENDING,
                             snooze_count=0, scheduled_for__gt=now).delete()


# ------------------------------------------------------------------ queries

def doses_for_day(user, day):
    return (DoseEvent.objects.filter(user=user, local_date=day)
            .select_related('medication', 'schedule').order_by('scheduled_for', 'id'))


def today_overview(user, now=None):
    now = now or timezone.now()
    ensure_doses(user, now)
    today = local_today(user, now)
    doses = list(doses_for_day(user, today))
    states = {d.pk: d.state(now) for d in doses}
    upcoming = (DoseEvent.objects.filter(user=user, status=DoseEvent.Status.PENDING,
                                         scheduled_for__gt=now - DUE_WINDOW,
                                         medication__status=Medication.Status.ACTIVE)
                .select_related('medication').order_by('scheduled_for'))
    next_dose = next((d for d in upcoming if d.state(now) in ('due', 'upcoming')), None)
    counts = {key: sum(1 for s in states.values() if s == key)
              for key in ('taken', 'skipped', 'due', 'upcoming', 'not_recorded')}
    return {
        'today': today, 'now': now, 'doses': doses, 'states': states,
        'next_dose': next_dose, 'counts': counts, 'total': len(doses),
    }


# ------------------------------------------------------------------ actions

def _owned(user, dose_id):
    try:
        return DoseEvent.objects.select_related('medication').get(pk=dose_id, user=user)
    except DoseEvent.DoesNotExist:
        raise DoseEvent.DoesNotExist


@transaction.atomic
def mark_taken(dose, now=None, actor=None):
    """Record a dose as taken by the user. Idempotent: a second call changes
    nothing and deducts nothing. Returns (changed, shortfall)."""
    now = now or timezone.now()
    if dose.status == DoseEvent.Status.TAKEN:
        return False, 0
    if dose.status == DoseEvent.Status.SKIPPED:
        raise DoseActionError(gettext('This dose is recorded as skipped. Undo it first if that was a mistake.'))
    if dose.scheduled_for - now > datetime.timedelta(hours=12):
        raise DoseActionError(gettext('This dose is not due yet.'))
    updated = DoseEvent.objects.filter(pk=dose.pk, status=DoseEvent.Status.PENDING).update(
        status=DoseEvent.Status.TAKEN, recorded_at=now, snoozed_until=None, updated_at=now,
        recorded_by=actor if actor is not None else dose.user)
    if not updated:  # someone else recorded it in the meantime
        dose.refresh_from_db()
        return False, 0
    dose.refresh_from_db()
    _, shortfall = medicine_services.consume_for_dose(dose.medication, dose)
    Notification.objects.filter(dose=dose, read_at__isnull=True).update(read_at=now)
    _check_low_stock(dose.medication)
    return True, shortfall


@transaction.atomic
def mark_skipped(dose, now=None, actor=None):
    now = now or timezone.now()
    if dose.status == DoseEvent.Status.SKIPPED:
        return False
    if dose.status == DoseEvent.Status.TAKEN:
        raise DoseActionError(gettext('This dose is recorded as taken. Undo it first if that was a mistake.'))
    updated = DoseEvent.objects.filter(pk=dose.pk, status=DoseEvent.Status.PENDING).update(
        status=DoseEvent.Status.SKIPPED, recorded_at=now, snoozed_until=None, updated_at=now,
        recorded_by=actor if actor is not None else dose.user)
    dose.refresh_from_db()
    Notification.objects.filter(dose=dose, read_at__isnull=True).update(read_at=now)
    return bool(updated)


@transaction.atomic
def snooze(dose, minutes, now=None):
    now = now or timezone.now()
    if minutes not in SNOOZE_CHOICES:
        raise DoseActionError(gettext('Choose 10, 15, 30 or 60 minutes.'))
    if dose.status != DoseEvent.Status.PENDING:
        raise DoseActionError(gettext('Only a dose that is not recorded yet can be snoozed.'))
    if dose.due_at > now + datetime.timedelta(minutes=15):
        raise DoseActionError(gettext('This dose is not due yet.'))
    if dose.snooze_count >= MAX_SNOOZES:
        raise DoseActionError(gettext('This reminder has been snoozed too many times. Record it as taken or skipped.'))
    dose.snoozed_until = now + datetime.timedelta(minutes=minutes)
    dose.snooze_count += 1
    dose.save(update_fields=['snoozed_until', 'snooze_count', 'updated_at'])
    Notification.objects.filter(dose=dose, read_at__isnull=True).update(read_at=now)
    return dose


@transaction.atomic
def undo(dose, now=None):
    """Return a recorded dose to 'not recorded' (for mistakes). Stock deducted
    for it is given back exactly."""
    now = now or timezone.now()
    if dose.status == DoseEvent.Status.PENDING:
        return False
    if dose.status == DoseEvent.Status.TAKEN:
        medicine_services.restore_for_dose(dose.medication, dose)
    dose.status = DoseEvent.Status.PENDING
    dose.recorded_at = None
    dose.recorded_by = None
    dose.save(update_fields=['status', 'recorded_at', 'recorded_by', 'updated_at'])
    return True


# ------------------------------------------------------------------ notifications

def _notify(user, key, kind, title, body='', url='', medication=None, dose=None):
    """Create a notification once per event (dedupe_key)."""
    try:
        with transaction.atomic():
            notification, created = Notification.objects.get_or_create(
                user=user, dedupe_key=key,
                defaults={'kind': kind, 'title': title[:120], 'body': body[:300], 'url': url,
                          'medication': medication, 'dose': dose})
    except IntegrityError:  # created concurrently
        return Notification.objects.get(user=user, dedupe_key=key), False
    return notification, created


def _check_low_stock(medication):
    medication.refresh_from_db()
    if not medication.is_low_stock:
        return None
    # One notification per time the stock falls to or below the threshold.
    last_above = medication.adjustments.filter(quantity_after__gt=medication.low_stock_threshold).first()
    crossing = medication.adjustments.order_by('id')
    if last_above is not None:
        crossing = crossing.filter(id__gt=last_above.id)
    crossing = crossing.first()
    key = f'low:{medication.pk}:{crossing.pk if crossing else 0}'
    unit = medication.unit_label
    return _notify(medication.user, key, Notification.Kind.LOW_STOCK,
                   gettext('{display_name}: running low').format(display_name=medication.display_name),
                   gettext('{normalize:f} {unit} left. Consider asking your pharmacy or doctor in time.').format(normalize=medication.stock_quantity.normalize(), unit=unit),
                   reverse('medicines:inventory'), medication=medication)


def collect_notifications(user, now=None):
    """Create in-app notifications for doses that are due now and for low stock.
    Called whenever the user opens a page or the browser polls."""
    now = now or timezone.now()
    ensure_doses(user, now)
    due = (DoseEvent.objects.filter(user=user, status=DoseEvent.Status.PENDING,
                                    medication__status=Medication.Status.ACTIVE)
           .select_related('medication'))
    tz = user_tz(user)
    for dose in due:
        if dose.due_at <= now and now - dose.due_at <= DUE_WINDOW:
            local = dose.scheduled_for.astimezone(tz)
            amount = f'{dose.dose_amount.normalize():f} {dose.medication.unit_label}'
            _notify(user, f'dose:{dose.pk}:{dose.snooze_count}', Notification.Kind.DOSE_DUE,
                    gettext('Time for {display_name}').format(display_name=dose.medication.display_name),
                    gettext('{amount} · planned for {local:%H:%M}').format(amount=amount, local=local), reverse('reminders:today'),
                    medication=dose.medication, dose=dose)
    for medication in medicine_services.low_stock(user):
        _check_low_stock(medication)


# Delivery channels. Only "in_app" exists today (the browser shows these while a
# MY HEALTH page is open). A future push channel (Web Push / Firebase for the
# mobile apps) would read the same Notification rows and set its own
# delivered timestamp — no change to how notifications are created.
DELIVERY_CHANNELS = ('in_app',)
