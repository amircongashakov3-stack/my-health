"""Available slots, generated only from a doctor's configured schedule.

All times are computed in the DOCTOR's time zone and stored in UTC. Local
times that do not exist (DST gaps) are skipped; ambiguous local times use the
first occurrence. A slot is free unless it overlaps a break, a day off or a
CONFIRMED appointment (requests do not block — the provider decides).
"""

import datetime
from dataclasses import dataclass

from django.utils import timezone

from .models import Appointment

LEAD_TIME = datetime.timedelta(hours=1)        # no requests for slots starting within the next hour
BOOKING_WINDOW_DAYS = 90
UTC = datetime.timezone.utc


@dataclass(frozen=True)
class Slot:
    starts_at: datetime.datetime
    ends_at: datetime.datetime
    clinic_id: int = None


def _local(day, time_of_day, tz):
    """Aware datetime for a local wall time, or None if it does not exist (DST gap)."""
    naive = datetime.datetime.combine(day, time_of_day)
    aware = naive.replace(tzinfo=tz, fold=0)
    if aware.astimezone(UTC).astimezone(tz).replace(tzinfo=None) != naive:
        return None
    return aware


def _overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and b_start < a_end


def day_slots(doctor, day, now=None, clinic_id=None):
    """Free slots of ``doctor`` on the local date ``day``."""
    now = now or timezone.now()
    if not doctor.is_active or not doctor.accepts_appointments:
        return []
    today = now.astimezone(doctor.tz).date()
    if day < today or day > today + datetime.timedelta(days=BOOKING_WINDOW_DAYS):
        return []
    if doctor.time_off.filter(start_date__lte=day, end_date__gte=day).exists():
        return []
    tz = doctor.tz
    duration = datetime.timedelta(minutes=doctor.appointment_minutes)
    weekday = day.weekday()
    breaks = [(b.start_time, b.end_time) for b in doctor.breaks.filter(weekday=weekday)]
    day_start = _local(day, datetime.time(0, 0), tz) or datetime.datetime.combine(day, datetime.time(0, 0), tz)
    confirmed = list(Appointment.objects.filter(
        doctor=doctor, status=Appointment.Status.CONFIRMED,
        starts_at__lt=day_start + datetime.timedelta(days=2), ends_at__gt=day_start - datetime.timedelta(days=1))
        .values_list('starts_at', 'ends_at'))
    slots = []
    for hours in doctor.working_hours.filter(weekday=weekday).order_by('start_time'):
        if clinic_id is not None and hours.clinic_id not in (None, clinic_id):
            continue
        cursor = datetime.datetime.combine(day, hours.start_time)
        end = datetime.datetime.combine(day, hours.end_time)
        while cursor + duration <= end:
            local_start = _local(day, cursor.time(), tz)
            local_end_naive = cursor + duration
            cursor_next = cursor + duration
            if local_start is not None:
                in_break = any(_overlaps(cursor.time(), local_end_naive.time(), b0, b1) for b0, b1 in breaks)
                starts = local_start.astimezone(UTC)
                ends = starts + duration
                taken = any(_overlaps(starts, ends, s, e) for s, e in confirmed)
                if not in_break and not taken and starts >= now + LEAD_TIME:
                    slots.append(Slot(starts, ends, hours.clinic_id or clinic_id))
            cursor = cursor_next
    return slots


def find_slot(doctor, starts_at, now=None, clinic_id=None):
    """The free slot that starts exactly at ``starts_at`` (aware), or None."""
    if starts_at is None or timezone.is_naive(starts_at):
        return None
    day = starts_at.astimezone(doctor.tz).date()
    for slot in day_slots(doctor, day, now=now, clinic_id=clinic_id):
        if slot.starts_at == starts_at.astimezone(UTC):
            return slot
    return None
