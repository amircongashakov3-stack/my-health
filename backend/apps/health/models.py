"""Personal health: medical profile, measurements and their change history.

Validation bounds below are *plausible-input* limits that catch typing
mistakes (e.g. 700 kg). They are not clinical reference ranges, and the
app never labels a value as normal or abnormal.
"""

import datetime
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.translation import gettext, gettext_lazy


class HealthProfile(models.Model):
    """Medical details that are not part of the account itself.

    Name, date of birth, country and city live on ``accounts.User``.
    """

    class Sex(models.TextChoices):
        FEMALE = 'female', gettext_lazy('Female')
        MALE = 'male', gettext_lazy('Male')
        OTHER = 'other', gettext_lazy('Other')
        UNSPECIFIED = 'unspecified', gettext_lazy('Prefer not to say')

    class BloodType(models.TextChoices):
        UNKNOWN = '', gettext_lazy('Unknown')
        O_POS = 'O+', 'O+'
        O_NEG = 'O-', 'O−'
        A_POS = 'A+', 'A+'
        A_NEG = 'A-', 'A−'
        B_POS = 'B+', 'B+'
        B_NEG = 'B-', 'B−'
        AB_POS = 'AB+', gettext_lazy('AB+')
        AB_NEG = 'AB-', gettext_lazy('AB−')

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='health_profile')
    sex = models.CharField(max_length=12, choices=Sex.choices, default=Sex.UNSPECIFIED)
    blood_type = models.CharField(max_length=3, choices=BloodType.choices, blank=True)
    blood_type_confirmed = models.BooleanField(
        default=False,
        help_text=gettext_lazy('Tick only if the blood type was confirmed by a laboratory or medical document.'))
    allergies = models.TextField(blank=True)
    chronic_conditions = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return gettext('Health profile of {user}').format(user=self.user)

    def save(self, *args, **kwargs):
        if not self.blood_type:
            self.blood_type_confirmed = False
        super().save(*args, **kwargs)


class Measurement(models.Model):
    class Kind(models.TextChoices):
        WEIGHT = 'weight', gettext_lazy('Weight')
        BLOOD_PRESSURE = 'blood_pressure', gettext_lazy('Blood pressure')
        PULSE = 'pulse', gettext_lazy('Pulse')
        TEMPERATURE = 'temperature', gettext_lazy('Body temperature')
        SLEEP = 'sleep', gettext_lazy('Sleep')
        ACTIVITY = 'activity', gettext_lazy('Physical activity')
        HEIGHT = 'height', gettext_lazy('Height')

    # kind -> (unit, min, max, decimal places)
    SPEC = {
        Kind.WEIGHT: ('kg', Decimal('1'), Decimal('500'), 1),
        Kind.BLOOD_PRESSURE: ('mmHg', Decimal('40'), Decimal('300'), 0),
        Kind.PULSE: ('bpm', Decimal('20'), Decimal('250'), 0),
        Kind.TEMPERATURE: ('°C', Decimal('30'), Decimal('45'), 1),
        Kind.SLEEP: ('h', Decimal('0.1'), Decimal('24'), 1),
        Kind.ACTIVITY: ('min', Decimal('1'), Decimal('1440'), 0),
        Kind.HEIGHT: ('cm', Decimal('30'), Decimal('260'), 1),
    }
    DIASTOLIC_RANGE = (Decimal('20'), Decimal('200'))

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='measurements')
    kind = models.CharField(max_length=20, choices=Kind.choices, db_index=True)
    # Main value (systolic for blood pressure, hours for sleep, minutes for activity)
    value = models.DecimalField(max_digits=7, decimal_places=2)
    # Diastolic for blood pressure; empty for every other kind
    value2 = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    unit = models.CharField(max_length=8, editable=False)
    activity_type = models.CharField(max_length=60, blank=True,
                                     help_text=gettext_lazy('For physical activity, e.g. walking.'))
    measured_at = models.DateTimeField(db_index=True)
    comment = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-measured_at', '-id']
        indexes = [models.Index(fields=['user', 'kind', 'measured_at'])]

    def __str__(self):
        return f'{self.get_kind_display()} {self.display_value} ({self.measured_at:%Y-%m-%d})'

    @classmethod
    def unit_for(cls, kind):
        return cls.SPEC[kind][0]

    def save(self, *args, **kwargs):
        self.unit = self.unit_for(self.kind)
        if self.kind != self.Kind.BLOOD_PRESSURE:
            self.value2 = None
        if self.kind != self.Kind.ACTIVITY:
            self.activity_type = ''
        super().save(*args, **kwargs)

    @staticmethod
    def _fmt(number, places):
        if number is None:
            return ''
        return f'{number:.{places}f}'

    @property
    def display_value(self):
        places = self.SPEC[self.kind][3]
        if self.kind == self.Kind.BLOOD_PRESSURE:
            return f'{self._fmt(self.value, 0)}/{self._fmt(self.value2, 0)}'
        return self._fmt(self.value, places)

    @staticmethod
    def _canonical(number):
        # Same text whether the Decimal came from a form ('72.5') or the DB ('72.50').
        return None if number is None else f'{Decimal(number).quantize(Decimal("0.01"))}'

    def snapshot(self):
        """Plain dict used for the change history."""
        return {
            'kind': self.kind,
            'value': self._canonical(self.value),
            'value2': self._canonical(self.value2),
            'unit': self.unit,
            'activity_type': self.activity_type,
            'measured_at': self.measured_at.isoformat(),
            'comment': self.comment,
        }


class MeasurementRevision(models.Model):
    """Every create / update / delete of a measurement, with a snapshot.

    Kept after a measurement is deleted (measurement becomes NULL) so the
    owner can see what was removed. Deleted together with the account.
    """

    class Action(models.TextChoices):
        CREATED = 'created', gettext_lazy('Created')
        UPDATED = 'updated', gettext_lazy('Updated')
        DELETED = 'deleted', gettext_lazy('Deleted')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='measurement_revisions')
    measurement = models.ForeignKey(Measurement, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='revisions')
    measurement_ref = models.PositiveBigIntegerField(db_index=True)
    action = models.CharField(max_length=10, choices=Action.choices)
    snapshot = models.JSONField()
    changed_fields = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return gettext('{action} measurement #{measurement_ref}').format(action=self.action, measurement_ref=self.measurement_ref)

    FIELD_LABELS = {'value': 'value', 'value2': 'diastolic', 'measured_at': 'date and time',
                    'comment': 'comment', 'activity_type': 'activity type', 'unit': 'unit',
                    'kind': 'type'}

    @property
    def changed_labels(self):
        return [self.FIELD_LABELS.get(name, name) for name in self.changed_fields]

    @property
    def measured_at(self):
        raw = self.snapshot.get('measured_at')
        return datetime.datetime.fromisoformat(raw) if raw else None

    @property
    def kind_label(self):
        kind = self.snapshot.get('kind')
        return Measurement.Kind(kind).label if kind in Measurement.Kind.values else kind

    @property
    def display_value(self):
        """Human-readable value from the snapshot, e.g. '120/80 mmHg'."""
        snap = self.snapshot
        kind = snap.get('kind')
        places = Measurement.SPEC.get(kind, ('', 0, 0, 1))[3]
        value = Decimal(snap['value'])
        if kind == Measurement.Kind.BLOOD_PRESSURE and snap.get('value2') is not None:
            text = f'{value:.0f}/{Decimal(snap["value2"]):.0f}'
        else:
            text = f'{value:.{places}f}'
        return f'{text} {snap.get("unit", "")}'.strip()
