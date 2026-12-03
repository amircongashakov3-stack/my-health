"""Stage 16 — two-step verification pages: verify (after password or for admin step-up), setup,
recovery codes, disable. Every change requires the current password AND a valid code."""

import time

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import mfa

PENDING_MAX_AGE = 300


def _safe_next(request, value, default='/app/'):
    if value and url_has_allowed_host_and_scheme(value, {request.get_host()}, require_https=request.is_secure()):
        return value
    return default


def _error(exc):
    return {'locked': gettext('Too many wrong codes. Wait 15 minutes and try again.'),
            'no_device': gettext('Two-step verification is not set up for this account.')}.get(
        str(exc), gettext('The code is not correct or was already used.'))


def verify(request):
    """Second factor after the password (pending login) or step-up for a signed-in session."""
    User = get_user_model()
    pending = request.session.get(mfa.SESSION_PENDING)
    if request.user.is_authenticated:
        user, mode = request.user, 'stepup'
    elif pending and time.time() - pending.get('ts', 0) <= PENDING_MAX_AGE:
        user, mode = User.objects.filter(pk=pending.get('uid'), is_active=True).first(), 'login'
        if user is None or user.get_session_auth_hash() != pending.get('hash'):
            user = None
    else:
        user, mode = None, None
    if user is None:
        request.session.pop(mfa.SESSION_PENDING, None)
        messages.error(request, gettext('Please sign in again.'))
        return redirect('accounts:login')
    if not mfa.has_mfa(user):
        return redirect('accounts:mfa_setup')
    next_url = _safe_next(request, request.GET.get('next') or request.POST.get('next') or (pending or {}).get('next'))
    if request.method == 'POST':
        try:
            how = mfa.verify(user, request.POST.get('code'), request)
        except mfa.MFAError as exc:
            messages.error(request, _error(exc))
        else:
            if mode == 'login':
                remember = pending.get('remember')
                login(request, user, backend='django.contrib.auth.backends.ModelBackend')
                if not remember:
                    request.session.set_expiry(0)
            mfa.mark_verified(request)
            log_action(AuditLog.Action.MFA_VERIFIED, request=request, user=user, method=how)
            if how == 'recovery':
                messages.warning(request, gettext('You used a recovery code. %(n)s left — create new codes if you are '
                                                  'running out.') % {'n': mfa.remaining_recovery_codes(user)})
            return redirect(next_url)
    return render(request, 'accounts/mfa/verify.html', {'next': next_url, 'mode': mode})


def _password_ok(request):
    if request.user.check_password(request.POST.get('password') or ''):
        return True
    log_action(AuditLog.Action.MFA_FAILED, request=request, user=request.user, reason='password')
    messages.error(request, gettext('Your password is not correct.'))
    return False


@login_required
def setup(request):
    user = request.user
    if getattr(request, 'account', user).pk != user.pk or user.is_family_profile:
        return redirect('core:dashboard')
    device = mfa.device_for(user)
    next_url = _safe_next(request, request.GET.get('next') or request.POST.get('next'), '/app/settings/')
    if device and device.is_active:
        return _manage(request, user, next_url)
    if request.method == 'POST':
        try:
            codes = mfa.confirm_enrollment(user, request.POST.get('code'), request)
        except mfa.MFAError as exc:
            messages.error(request, _error(exc))
        else:
            mfa.mark_verified(request)
            mfa.revoke_other_sessions(user, keep_key=request.session.session_key)
            messages.success(request, gettext('Two-step verification is on.'))
            return render(request, 'accounts/mfa/codes.html', {'codes': codes, 'next': next_url})
    if device is None:
        secret = mfa.start_enrollment(user)
    else:
        secret = mfa.decrypt(device.secret_encrypted)
    uri = mfa.otpauth_uri(secret, user.email)
    grouped = ' '.join(secret[i:i + 4] for i in range(0, len(secret), 4))
    return render(request, 'accounts/mfa/setup.html', {'qr': mfa.qr_svg(uri), 'secret': grouped, 'next': next_url})


def _manage(request, user, next_url):
    if request.method == 'POST':
        action = request.POST.get('action')
        if _password_ok(request):
            try:
                mfa.verify(user, request.POST.get('code'), request)
            except mfa.MFAError as exc:
                messages.error(request, _error(exc))
            else:
                if action == 'regenerate':
                    codes = mfa.new_recovery_codes(user)
                    log_action(AuditLog.Action.MFA_CHANGE, request=request, user=user, step='recovery_codes_renewed')
                    mfa.revoke_other_sessions(user, keep_key=request.session.session_key)
                    return render(request, 'accounts/mfa/codes.html', {'codes': codes, 'next': next_url})
                if action == 'disable':
                    mfa.disable(user, request)
                    request.session.pop(mfa.SESSION_VERIFIED, None)
                    request.session.cycle_key()
                    mfa.revoke_other_sessions(user, keep_key=request.session.session_key)
                    messages.success(request, gettext('Two-step verification is off.'))
                    return redirect('accounts:settings')
        return redirect('accounts:mfa_setup')
    from apps.platform_admin.rbac import is_admin
    return render(request, 'accounts/mfa/manage.html', {
        'remaining': mfa.remaining_recovery_codes(user), 'device': mfa.device_for(user),
        'privileged': user.is_superuser or user.is_staff or is_admin(user)})
