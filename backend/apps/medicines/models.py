"""Medicines the user takes, and their stock.

A medication is always entered or confirmed by the user. MY HEALTH never
prescribes, changes a dose or creates a schedule on its own.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.prescriptions.models import PrescriptionItem
from django.utils.translation import gettext_lazy


class Medication(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', gettext_lazy('Active')
        PAUSED = 'paused', gettext_lazy('Paused')
        COMPLETED = 'completed', gettext_lazy('Completed')

    class Source(models.TextChoices):
        MANUAL = 'manual', gettext_lazy('Added manually')
        PRESCRIPTION = 'prescription', gettext_lazy('From a confirmed prescription')

    class Unit(models.TextChoices):
        TABLET = 'tablet', gettext_lazy('tablet(s)')
        CAPSULE = 'capsule', gettext_lazy('capsule(s)')
        ML = 'ml', gettext_lazy('ml')
        DROP = 'drop', gettext_lazy('drop(s)')
        PUFF = 'puff', gettext_lazy('puff(s)')
        SACHET = 'sachet', gettext_lazy('sachet(s)')
        AMPOULE = 'ampoule', gettext_lazy('ampoule(s)')
        APPLICATION = 'application', gettext_lazy('application(s)')
        UNIT = 'unit', gettext_lazy('unit(s)')
        DOSE = 'dose', gettext_lazy('dose(s)')

    Form = PrescriptionItem.Form

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='medications')
    name = models.CharField(max_length=160)
    strength = models.CharField(max_length=60, blank=True, help_text=gettext_lazy('As prescribed, e.g. 500 mg.'))
    form = models.CharField(max_length=16, choices=Form.choices, blank=True)
    instructions = models.CharField(max_length=300, blank=True,
                                    help_text=gettext_lazy("As written by the doctor, e.g. '1 tablet twice a day'."))
    notes = models.TextField(blank=True)
    unit = models.CharField(max_length=12, choices=Unit.choices, default=Unit.TABLET,
                            help_text=gettext_lazy('What one dose and the stock are counted in.'))

    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE,
                              db_index=True)
    # Doses are generated only from this moment on (set at creation and on resume),
    # so a paused period never produces "missed" doses.
    doses_from = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    source = models.CharField(max_length=14, choices=Source.choices, default=Source.MANUAL)
    source_item = models.ForeignKey(PrescriptionItem, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='medications')
    details_confirmed_at = models.DateTimeField(
        null=True, blank=True,
        help_text=gettext_lazy('When the user confirmed the details match their prescription.'))

    # Inventory (None = not tracked)
    stock_quantity = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    low_stock_threshold = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        constraints = [
            models.CheckConstraint(condition=models.Q(stock_quantity__gte=0) |
                                   models.Q(stock_quantity__isnull=True),
                                   name='medication_stock_not_negative'),
        ]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        return f'{self.name} {self.strength}'.strip()

    @property
    def tracks_stock(self):
        return self.stock_quantity is not None

    @property
    def is_low_stock(self):
        return (self.tracks_stock and self.low_stock_threshold is not None
                and self.stock_quantity <= self.low_stock_threshold)

    @property
    def unit_label(self):
        return self.get_unit_display()

    def is_running_on(self, day):
        if self.status != self.Status.ACTIVE:
            return False
        if day < self.start_date:
            return False
        return self.end_date is None or day <= self.end_date


class InventoryAdjustment(models.Model):
    """Every change of stock, so the current number can always be explained."""

    class Reason(models.TextChoices):
        INITIAL = 'initial', gettext_lazy('Starting amount')
        DOSE_TAKEN = 'dose_taken', gettext_lazy('Dose taken')
        DOSE_UNDONE = 'dose_undone', gettext_lazy('Dose record undone')
        REFILL = 'refill', gettext_lazy('Refill added')
        CORRECTION = 'correction', gettext_lazy('Set by you')

    medication = models.ForeignKey(Medication, on_delete=models.CASCADE, related_name='adjustments')
    change = models.DecimalField(max_digits=9, decimal_places=2)
    quantity_after = models.DecimalField(max_digits=9, decimal_places=2)
    reason = models.CharField(max_length=12, choices=Reason.choices)
    dose = models.ForeignKey('reminders.DoseEvent', null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='adjustments')
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.medication_id}: {self.change:+} → {self.quantity_after}'


ZERO = Decimal('0')
