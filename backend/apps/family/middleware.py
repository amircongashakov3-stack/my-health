"""Medical profile context.

``request.account`` is always the signed-in person. On MEDICAL pages and APIs
only, and only with an active, granted, non-archived FamilyAccess, the subject
of the request (``request.user``) becomes the chosen family member's medical
profile account, so all existing medical modules work unchanged and stay
isolated per person. Everywhere else ``request.user`` is the account.

* Web pages: the chosen profile is kept in the session (profile switcher).
* API: chosen per request with the ``X-Profile-Id`` header (no hidden state).
* Writes are checked against the role (matrix in services.py); deleting
  needs the owner role.
* A form shown for one profile can never be saved into another one: every web
  POST on a medical page carries ``_profile`` (added by app.js) and must match
  the profile that is open now — otherwise nothing is saved (409).
* Access that was revoked or archived ends immediately: the next request is
  refused and the session falls back to the person's own profile.
"""

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import Resolver404, resolve

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import services
from django.utils.translation import gettext

SESSION_KEY = 'family_profile_id'
HEADER = 'X-Profile-Id'
SAFE = ('GET', 'HEAD', 'OPTIONS', 'TRACE')


class ProfileContext:
    def __init__(self, access):
        self.access = access
        self.member = access.member
        self.role = access.role

    @property
    def role_label(self):
        return self.access.get_role_display()

    def can_write(self, namespace):
        return services.can_write(self.role, namespace)


def _namespace(path):
    try:
        match = resolve(path)
    except Resolver404:
        return None, None
    return (match.namespaces[0] if match.namespaces else ''), match.url_name or ''


def _refuse(request, is_api, status, message):
    if is_api:
        return JsonResponse({'detail': message}, status=status)
    response = HttpResponse(
        '<!doctype html><meta charset="utf-8"><title>Not saved</title>'
        '<body style="font-family:system-ui;max-width:560px;margin:60px auto;padding:0 16px">'
        f'<h1>Nothing was saved</h1><p>{message}</p><p><a href="/app/family/">Family Health</a> · '
        '<a href="/app/">Overview</a></p></body>', status=status)
    return response


class ProfileContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        request.account = user
        request.family_profile = None
        if not getattr(user, 'is_authenticated', False):
            return self.get_response(request)
        namespace, url_name = _namespace(request.path_info)
        is_api = request.path_info.startswith('/api/')
        medical = namespace in services.MEDICAL_NAMESPACES
        unsafe = request.method not in SAFE

        if user.is_family_profile:          # never possible through login; refuse defensively
            return _refuse(request, is_api, 403, gettext('This profile cannot be used directly.'))

        if is_api:
            raw = request.headers.get(HEADER, '').strip()
            wanted = None if raw in ('', 'self') else raw
        else:
            wanted = request.session.get(SESSION_KEY)

        if not medical:
            return self.get_response(request)

        if wanted is None:
            # Own profile. A form that was shown for another profile is refused.
            if not is_api and unsafe and request.POST.get('_profile', 'self') not in ('', 'self'):
                return _refuse(request, is_api, 409, gettext('This form was opened for another family member, but '
                                                     'your own profile is open now. Reload the page.'))
            return self.get_response(request)

        access = services.access_for(user, wanted)
        if access is None:
            log_action(AuditLog.Action.FAMILY_DENIED, request=request, user=user, path_kind=namespace)
            if is_api:
                return _refuse(request, True, 404, gettext('No access to this profile.'))
            request.session.pop(SESSION_KEY, None)
            if unsafe:
                return _refuse(request, False, 403, gettext('Your access to that family member\'s profile has ended. '
                                                    'Your own profile is open again.'))
            messages.warning(request, gettext('Your access to that profile has ended. Your own profile is open again.'))
            return redirect('family:dashboard')

        if unsafe:
            if not is_api:
                marker = request.POST.get('_profile') or request.headers.get(HEADER, '')
                if str(marker) != str(access.member_id):
                    return _refuse(request, False, 409, gettext('This form was opened for a different profile than '
                                                        'the one open now. Reload the page and check whose '
                                                        'profile you are editing.'))
            if not services.can_write(access.role, namespace):
                log_action(AuditLog.Action.FAMILY_DENIED, request=request, user=user, member=access.member_id,
                           role=access.role, path_kind=namespace, write=True)
                return _refuse(request, is_api, 403, gettext('Your role ({lower}) does not allow this change.').format(lower=access.get_role_display().lower()))
            if (request.method == 'DELETE' or 'delete' in url_name) and not services.can_delete(access.role, namespace):
                return _refuse(request, is_api, 403, gettext('Only the owner of this profile can delete records.'))

        request.user = access.member.profile_user
        request.family_profile = ProfileContext(access)
        return self.get_response(request)
