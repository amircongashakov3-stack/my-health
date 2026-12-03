"""Сон и восстановление: личные медицинские данные одного медицинского профиля (user)."""

import datetime

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy

from backend_2.deletion import MyagkoeUdalenieModel
from backend_2.managers import AktivnyeZapisiManager, ZapisSnaQuerySet


def realnye_minuty(nachalo, konec):
    """Минуты реального времени: обе даты переводятся в UTC (иначе ошибка при переводе часов)."""
    utc = datetime.timezone.utc
    return int((konec.astimezone(utc) - nachalo.astimezone(utc)).total_seconds() // 60)


class PlanSna(models.Model):
    class Aktivnost(models.TextChoices):
        UNSET = '', gettext_lazy('Not specified')
        LOW = 'low', gettext_lazy('Low activity')
        MODERATE = 'moderate', gettext_lazy('Moderate activity')
        HIGH = 'high', gettext_lazy('High activity')

    class GrafikRaboty(models.TextChoices):
        UNSET = '', gettext_lazy('Not specified')
        DAY = 'day', gettext_lazy('Daytime')
        NIGHT = 'night', gettext_lazy('Nighttime')
        ROTATING = 'rotating', gettext_lazy('Rotating shifts')
        FLEXIBLE = 'flexible', gettext_lazy('Flexible schedule')
        OTHER = 'other', gettext_lazy('Other')

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='sleep_plan')
    activity_level = models.CharField(max_length=10, choices=Aktivnost.choices, blank=True)
    work_schedule = models.CharField(max_length=10, choices=GrafikRaboty.choices, blank=True)
    wake_time = models.TimeField(null=True, blank=True)
    target_minutes = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(60), MaxValueValidator(20 * 60)])
    usual_minutes = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(60), MaxValueValidator(20 * 60)])
    fall_asleep_minutes = models.PositiveSmallIntegerField(default=15, validators=[MaxValueValidator(120)])
    remind_prepare = models.BooleanField(default=False)
    prepare_lead_minutes = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(5), MaxValueValidator(120)])
    remind_bedtime = models.BooleanField(default=False)
    remind_wake = models.BooleanField(default=False)
    remind_record = models.BooleanField(default=False)
    remind_weekly = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'PlanSna({self.user_id})'

    @property
    def est_napominaniya(self):
        return any((self.remind_prepare, self.remind_bedtime, self.remind_wake, self.remind_record,
                    self.remind_weekly))


class ZapisSna(MyagkoeUdalenieModel):
    class Tip(models.TextChoices):
        MAIN = 'main', gettext_lazy('Main sleep')
        NAP = 'nap', gettext_lazy('Daytime nap')
        OTHER = 'other', gettext_lazy('Other sleep period')

    class Kachestvo(models.IntegerChoices):
        VERY_POOR = 1, gettext_lazy('Very poor')
        POOR = 2, gettext_lazy('Poor')
        AVERAGE = 3, gettext_lazy('Average')
        GOOD = 4, gettext_lazy('Good')
        EXCELLENT = 5, gettext_lazy('Excellent')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='sleep_records')
    sleep_start = models.DateTimeField()
    woke_at = models.DateTimeField()
    awake_minutes = models.PositiveSmallIntegerField(default=0)
    duration_minutes = models.PositiveIntegerField(editable=False)
    local_date = models.DateField(editable=False)
    sleep_type = models.CharField(max_length=6, choices=Tip.choices, default=Tip.MAIN)
    quality = models.PositiveSmallIntegerField(choices=Kachestvo.choices, null=True, blank=True)
    awakenings = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(50)])
    notes = models.TextField(blank=True, max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = AktivnyeZapisiManager()
    vse_zapisi = ZapisSnaQuerySet.as_manager()

    class Meta:
        ordering = ['-sleep_start']
        indexes = [models.Index(fields=['user', 'local_date'], name='sleep_user_day_idx'),
                   models.Index(fields=['user', 'sleep_start'], name='sleep_user_start_idx')]
        constraints = [
            models.CheckConstraint(condition=Q(woke_at__gt=F('sleep_start')), name='sleep_wake_after_start'),
            models.CheckConstraint(condition=Q(quality__isnull=True) | Q(quality__gte=1, quality__lte=5),
                                   name='sleep_quality_1_5'),
            models.UniqueConstraint(fields=['user', 'sleep_start'], condition=Q(udaleno_v__isnull=True),
                                    name='sleep_unique_start'),
        ]

    def __str__(self):
        return f'{self.get_sleep_type_display()} {self.local_date} ({self.duration_minutes} min)'

    @property
    def interval_minut(self):
        return realnye_minuty(self.sleep_start, self.woke_at)

    def save(self, *args, **kwargs):
        from apps.reminders.services import user_tz
        self.duration_minutes = self.interval_minut - (self.awake_minutes or 0)
        self.local_date = self.woke_at.astimezone(user_tz(self.user)).date()
        super().save(*args, **kwargs)
