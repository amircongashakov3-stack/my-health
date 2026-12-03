"""Schedules, individual doses and in-app notifications."""

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.medicines.models import Medication
from django.utils.translation import gettext_lazy

WEEKDAYS = [(0, 'Mon'), (1, 'Tue'), (2, 'Wed'), (3, 'Thu'), (4, 'Fri'), (5, 'Sat'), (6, 'Sun')]
EVERY_DAY = 0b1111111


class Schedule(models.Model):
    """One intake time of a medication: a local time, dose and days of the week."""

    medication = models.ForeignKey(Medication, on_delete=models.CASCADE, related_name='schedules')
    time_of_day = models.TimeField(help_text=gettext_lazy("Local time in the user's time zone."))
    dose_amount = models.DecimalField(max_digits=7, decimal_places=2)
    # Bit 0 = Monday … bit 6 = Sunday
    weekdays = models.PositiveSmallIntegerField(default=EVERY_DAY)
    note = models.CharField(max_length=120, blank=True, help_text=gettext_lazy('e.g. after breakfast'))
    confirmed_at = models.DateTimeField(
        null=True, blank=True,
        help_text=gettext_lazy('For prescription medicines: when the user confirmed this matches the prescription.'))
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['time_of_day', 'id']

    def __str__(self):
        return f'{self.medication} at {self.time_of_day:%H:%M}'

    def runs_on(self, day):
        return bool(self.weekdays & (1 << day.weekday()))

    @property
    def weekday_list(self):
        return [index for index, _ in WEEKDAYS if self.weekdays & (1 << index)]

    @property
    def weekday_label(self):
        if self.weekdays == EVERY_DAY:
            return 'Every day'
        if self.weekdays == 0b0011111:
            return 'Weekdays'
        if self.weekdays == 0b1100000:
            return 'Weekends'
        return ', '.join(label for index, label in WEEKDAYS if self.weekdays & (1 << index))


class DoseEvent(models.Model):
    """One planned dose. Created once per schedule and local date."""

    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Not recorded yet')
        TAKEN = 'taken', gettext_lazy('Taken')
        SKIPPED = 'skipped', gettext_lazy('Skipped')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='dose_events')
    medication = models.ForeignKey(Medication, on_delete=models.CASCADE, related_name='doses')
    schedule = models.ForeignKey(Schedule, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='doses')
    # Stage 9: the person who recorded taken/skipped (the account, also when a
    # caregiver records it in a family member's profile). Never set automatically.
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='+')
    local_date = models.DateField(db_index=True)
    scheduled_for = models.DateTimeField(db_index=True)  # stored in UTC
    dose_amount = models.DecimalField(max_digits=7, decimal_places=2)

    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    recorded_at = models.DateTimeField(null=True, blank=True)
    snoozed_until = models.DateTimeField(null=True, blank=True)
    snooze_count = models.PositiveSmallIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['scheduled_for', 'id']
        constraints = [
            # Refreshing a page can never create the same dose twice.
            models.UniqueConstraint(fields=['schedule', 'local_date'], name='one_dose_per_schedule_day'),
        ]

    def __str__(self):
        return f'{self.medication} {self.scheduled_for:%Y-%m-%d %H:%M} ({self.status})'

    @property
    def due_at(self):
        return self.snoozed_until or self.scheduled_for

    def state(self, now=None):
        """Display state: upcoming / due / not_recorded / taken / skipped."""
        if self.status != self.Status.PENDING:
            return self.status
        now = now or timezone.now()
        if self.due_at > now:
            return 'upcoming'
        if now - self.due_at <= DUE_WINDOW:
            return 'due'
        return 'not_recorded'


class Notification(models.Model):
    """In-app notification. Browser notifications are shown from these while a
    MY HEALTH page is open; there is no background push delivery yet."""

    class Kind(models.TextChoices):
        DOSE_DUE = 'dose_due', gettext_lazy('Dose due')
        LOW_STOCK = 'low_stock', gettext_lazy('Low stock')
        COURSE_COMPLETED = 'course_completed', gettext_lazy('Course completed')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='notifications')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=200, blank=True)
    dedupe_key = models.CharField(max_length=80)
    medication = models.ForeignKey(Medication, null=True, blank=True, on_delete=models.CASCADE,
                                   related_name='notifications')
    dose = models.ForeignKey(DoseEvent, null=True, blank=True, on_delete=models.CASCADE,
                             related_name='notifications')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    browser_shown_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'dedupe_key'], name='one_notification_per_event'),
        ]

    def __str__(self):
        return f'{self.kind}: {self.title}'


DUE_WINDOW = timezone.timedelta(hours=2)
