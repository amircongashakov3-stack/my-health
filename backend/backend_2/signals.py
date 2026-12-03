"""Сигналы MY HEALTH. Подключаются в Backend2Config.ready() (backend_2/apps.py)."""

from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.family.models import FamilyMember
from apps.prescriptions.models import PrescriptionDocument
from apps.reports.models import LabDocument


@receiver(user_logged_in)
def pri_vhode(sender, request, user, **kwargs):
    log_action(AuditLog.Action.LOGIN, request=request, user=user)


@receiver(user_logged_out)
def pri_vyhode(sender, request, user, **kwargs):
    if user is not None:
        log_action(AuditLog.Action.LOGOUT, request=request, user=user)


@receiver(user_login_failed)
def pri_oshibke_vhoda(sender, credentials, request=None, **kwargs):
    """Пароль и e-mail не сохраняются: только HMAC e-mail для ограничения попыток входа."""
    from apps.accounts.throttle import account_key
    dannye = credentials or {}
    log_action(AuditLog.Action.LOGIN_FAILED, request=request,
               account_key=account_key(dannye.get('username') or dannye.get('email')))


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def udalit_profili_semyi(sender, instance, **kwargs):
    """Удаление аккаунта удаляет детские профили, которыми он управляет (аккаунты взрослых не трогаются)."""
    if not instance.is_family_profile:
        from apps.family.services import delete_dependent_profiles
        delete_dependent_profiles(instance)


@receiver(post_delete, sender=FamilyMember)
def udalit_foto_chlena_semyi(sender, instance, **kwargs):
    instance.delete_photo()


@receiver(post_delete, sender=PrescriptionDocument)
def udalit_fayl_recepta(sender, instance, **kwargs):
    """Файл на диске удаляется вместе с записью (в том числе при удалении аккаунта)."""
    instance.delete_file()


@receiver(post_delete, sender=LabDocument)
def udalit_fayl_analiza(sender, instance, **kwargs):
    instance.delete_file()
