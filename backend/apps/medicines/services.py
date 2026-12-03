"""Medication and stock logic shared by web views and the REST API."""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog

from .models import InventoryAdjustment, Medication
from django.utils.translation import gettext

ZERO = Decimal('0')


class StockError(ValueError):
    pass


def create_medication(user, data, *, source_item=None, details_confirmed=False, request=None):
    stock = data.pop('stock_quantity', None)
    medication = Medication(user=user, **data)
    if source_item is not None:
        medication.source = Medication.Source.PRESCRIPTION
        medication.source_item = source_item
        medication.details_confirmed_at = timezone.now() if details_confirmed else None
    with transaction.atomic():
        medication.save()
        if stock is not None:
            set_stock(medication, stock, reason=InventoryAdjustment.Reason.INITIAL, log=False)
            medication.refresh_from_db()
    log_action(AuditLog.Action.MEDICATION_CREATE, request=request, user=user,
               medication_id=medication.pk, source=medication.source)
    return medication


def update_medication(medication, data, request=None):
    """Update details (not stock: stock changes go through set_stock/adjust_stock)."""
    data.pop('stock_quantity', None)
    changed = sorted(k for k, v in data.items() if getattr(medication, k) != v)
    for key, value in data.items():
        setattr(medication, key, value)
    medication.save()
    if changed:
        log_action(AuditLog.Action.MEDICATION_UPDATE, request=request, user=medication.user,
                   medication_id=medication.pk, fields=changed)
    return changed


def set_status(medication, status, request=None, now=None):
    from apps.reminders.services import drop_future_untouched_doses

    now = now or timezone.now()
    if status == medication.status:
        return False
    previous = medication.status
    medication.status = status
    if status == Medication.Status.COMPLETED:
        medication.completed_at = now
    elif status == Medication.Status.ACTIVE:
        medication.completed_at = None
        # Resume: doses are generated from now on — the paused time never counts as missed.
        medication.doses_from = now
    medication.save(update_fields=['status', 'completed_at', 'doses_from', 'updated_at'])
    if status != Medication.Status.ACTIVE:
        drop_future_untouched_doses(medication, now)
    log_action(AuditLog.Action.MEDICATION_UPDATE, request=request, user=medication.user,
               medication_id=medication.pk, status_from=previous, status_to=status)
    return True


def delete_medication(medication, request=None):
    pk, user = medication.pk, medication.user
    medication.delete()
    log_action(AuditLog.Action.MEDICATION_DELETE, request=request, user=user, medication_id=pk)


# ------------------------------------------------------------------ stock

def _record(medication, change, reason, dose=None, note=''):
    return InventoryAdjustment.objects.create(
        medication=medication, change=change, quantity_after=medication.stock_quantity,
        reason=reason, dose=dose, note=note[:200])


@transaction.atomic
def set_stock(medication, quantity, reason=InventoryAdjustment.Reason.CORRECTION, note='',
              request=None, log=True):
    """Set the stock to an exact amount (or None to stop tracking)."""
    medication = Medication.objects.select_for_update().get(pk=medication.pk)
    if quantity is None:
        medication.stock_quantity = None
        medication.save(update_fields=['stock_quantity', 'updated_at'])
        return medication
    quantity = Decimal(quantity)
    if quantity < ZERO:
        raise StockError(gettext('Stock cannot be negative.'))
    before = medication.stock_quantity or ZERO
    medication.stock_quantity = quantity
    medication.save(update_fields=['stock_quantity', 'updated_at'])
    _record(medication, quantity - before, reason, note=note)
    if log:
        log_action(AuditLog.Action.STOCK_UPDATE, request=request, user=medication.user,
                   medication_id=medication.pk, reason=reason)
    return medication


@transaction.atomic
def add_stock(medication, amount, note='', request=None):
    """Add a refill. The amount must be positive."""
    amount = Decimal(amount)
    if amount <= ZERO:
        raise StockError(gettext('Enter an amount greater than zero.'))
    medication = Medication.objects.select_for_update().get(pk=medication.pk)
    medication.stock_quantity = (medication.stock_quantity or ZERO) + amount
    medication.save(update_fields=['stock_quantity', 'updated_at'])
    _record(medication, amount, InventoryAdjustment.Reason.REFILL, note=note)
    log_action(AuditLog.Action.STOCK_UPDATE, request=request, user=medication.user,
               medication_id=medication.pk, reason='refill')
    return medication


def consume_for_dose(medication, dose):
    """Deduct a taken dose. Never goes below zero.

    Returns (deducted amount, shortfall) — a shortfall means the recorded
    stock was lower than the dose, so the user should update it.
    """
    medication = Medication.objects.select_for_update().get(pk=medication.pk)
    if medication.stock_quantity is None:
        return ZERO, ZERO
    amount = dose.dose_amount
    deducted = min(amount, medication.stock_quantity)
    medication.stock_quantity -= deducted
    medication.save(update_fields=['stock_quantity', 'updated_at'])
    _record(medication, -deducted, InventoryAdjustment.Reason.DOSE_TAKEN, dose=dose)
    return deducted, amount - deducted


def restore_for_dose(medication, dose):
    """Give back exactly what was deducted for this dose (used by undo)."""
    medication = Medication.objects.select_for_update().get(pk=medication.pk)
    deducted = -sum((a.change for a in dose.adjustments.filter(
        reason__in=[InventoryAdjustment.Reason.DOSE_TAKEN, InventoryAdjustment.Reason.DOSE_UNDONE])),
        ZERO)
    if medication.stock_quantity is None or deducted <= ZERO:
        return ZERO
    medication.stock_quantity += deducted
    medication.save(update_fields=['stock_quantity', 'updated_at'])
    _record(medication, deducted, InventoryAdjustment.Reason.DOSE_UNDONE, dose=dose)
    return deducted


def low_stock(user):
    return [m for m in Medication.objects.filter(user=user, status=Medication.Status.ACTIVE)
            if m.is_low_stock]
