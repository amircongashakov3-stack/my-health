"""Connects existing modules to the notification center WITHOUT changing
their logic: handlers only read the saved record. A failure here is logged
(category only) and never breaks the original action (separate savepoint)."""

import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

logger = logging.getLogger(__name__)


def _safe(fn, *args):
    try:
        with transaction.atomic():
            fn(*args)
    except Exception as exc:                      # never break the medical action
        logger.warning('Notification producer %s failed: %s', getattr(fn, '__name__', '?'), type(exc).__name__)


@receiver(post_save, sender='reminders.Notification')
def legacy_created(sender, instance, created, **kwargs):
    if created:
        from . import producers
        _safe(producers.mirror_legacy, instance)


@receiver(post_save, sender='doctors.AppointmentEvent')
def appointment_event(sender, instance, created, **kwargs):
    if created:
        from . import producers
        _safe(producers.appointment_event, instance)


@receiver(post_save, sender='doctors.Message')
def doctor_message(sender, instance, created, **kwargs):
    if created:
        from . import producers
        _safe(producers.doctor_message, instance)


@receiver(post_save, sender='prescriptions.Prescription')
def prescription_saved(sender, instance, **kwargs):
    from . import producers
    _safe(producers.prescription, instance)


@receiver(post_save, sender='reports.LabReport')
def lab_report_saved(sender, instance, **kwargs):
    from . import producers
    _safe(producers.lab_report, instance)


@receiver(post_save, sender='family.FamilyAccess')
def family_access_saved(sender, instance, created, **kwargs):
    if instance.status == 'granted' and instance.revoked_at is None and (created or kwargs.get('update_fields') is None):
        from . import producers
        _safe(producers.family_access_granted, instance)


@receiver(post_save, sender='family.FamilyInvitation')
def family_invitation_created(sender, instance, created, **kwargs):
    if created:
        from . import producers
        _safe(producers.family_invitation, instance)


@receiver(post_save, sender='core.AuditLog')
def audit_created(sender, instance, created, **kwargs):
    if created and instance.action in ('password_change', 'password_reset_complete', 'login_failed'):
        from . import producers
        _safe(producers.security, instance)
