"""Права доступа MY HEALTH, которые используют страницы проекта.

Кто какой медицинский профиль может открыть, решает ProfileContextMiddleware (apps/family/middleware.py):
request.user — открытый медицинский профиль, request.account — человек, который вошёл.
"""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext

from apps.core.audit import log_action
from apps.core.models import AuditLog


class TolkoSvoiObektyMixin(LoginRequiredMixin):
    """CBV видит только объекты открытого профиля: чужой id даёт 404, а не 403 (не раскрываем, что он есть)."""

    def get_queryset(self):
        return super().get_queryset().filter(user=self.request.user)


def poluchit_svoy_obekt(zapros, vyborka, pk):
    return get_object_or_404(vyborka, pk=pk, user=zapros.user)


class EksportZapreshen(PermissionDenied):
    pass


def proverit_pravo_eksporta(zapros):
    """Экспорт PDF/CSV: владелец может всегда, остальные роли семьи — только с отдельным разрешением."""
    from apps.family.services import can_export
    chelovek = getattr(zapros, 'account', None) or zapros.user
    if not can_export(chelovek, getattr(zapros, 'family_profile', None)):
        log_action(AuditLog.Action.EXPORT_DENIED, request=zapros, user=chelovek)
        raise EksportZapreshen(gettext('Your access to this profile does not include exporting (PDF/CSV). '
                                       'Ask the owner to allow exports.'))
