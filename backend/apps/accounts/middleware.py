"""Stage 16 — two-step verification enforcement for EVERY request type (pages, REST API, Django
Admin), so the second factor cannot be bypassed by another login path (e.g. /admin/login/).

1. A signed-in account with MFA whose session has not completed the second factor may only reach
   the verification page, logout, static files and language switching.
2. Privileged accounts (superuser, staff, or any administration capability) must have MFA, and a
   recent verification (MFA_ADMIN_MAX_AGE_SECONDS) for /management/, /admin/ and
   /api/v1/management/.
"""

import time
import urllib.parse

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect

from . import mfa

ALWAYS = ('/static/', '/jsi18n/', '/i18n/setlang/', '/accounts/mfa/', '/accounts/logout/', '/api/v1/accounts/logout/',
          '/favicon')
ADMIN = ('/management/', '/admin/', '/api/v1/management/')


def _privileged(user):
    from apps.platform_admin.rbac import is_admin
    return user.is_superuser or user.is_staff or is_admin(user)


class MFAMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        user = getattr(request, 'user', None)
        if user is not None and not user.is_authenticated and request.session.get('_auth_user_id'):
            # Stage 16: the session belongs to a suspended/inactive account → end it for good, so a
            # later reactivation never brings an old session back.
            request.session.flush()
        if user is None or not user.is_authenticated or path.startswith(ALWAYS):
            return self.get_response(request)
        is_admin_path = path.startswith(ADMIN)
        enrolled = mfa.has_mfa(user)
        verified_at = mfa.session_verified_at(request)
        if enrolled and verified_at is None:
            return self._deny(request, 'mfa_required', 'accounts:mfa_verify')
        if is_admin_path and settings.MFA_REQUIRED_FOR_ADMINS and _privileged(user):
            if not enrolled:
                return self._deny(request, 'mfa_enrollment_required', 'accounts:mfa_setup')
            if time.time() - verified_at > settings.MFA_ADMIN_MAX_AGE_SECONDS:
                return self._deny(request, 'mfa_required', 'accounts:mfa_verify')
        return self.get_response(request)

    @staticmethod
    def _deny(request, code, view):
        if request.path.startswith('/api/'):
            return JsonResponse({'detail': 'Two-step verification required.', 'code': code}, status=403)
        from django.urls import reverse
        return redirect(f'{reverse(view)}?next={urllib.parse.quote(request.get_full_path())}')
