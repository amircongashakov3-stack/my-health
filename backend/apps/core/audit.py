"""Helpers for writing the audit log safely."""

import ipaddress
from .models import AuditLog

# Keys that must never end up in audit metadata.
FORBIDDEN_KEYS = {'password', 'password1', 'password2', 'new_password1', 'new_password2',
                  'old_password', 'password_confirm', 'token', 'uid', 'uidb64', 'csrfmiddlewaretoken'}


def client_ip(request):
    if request is None:
        return None
    # REMOTE_ADDR is trusted. Stage 17: behind our own reverse proxy (TRUSTED_PROXY_CIDRS) the
    # client address comes from X-Real-IP, which Nginx overwrites — client-sent values never count.
    remote = request.META.get('REMOTE_ADDR') or None
    if remote and _from_trusted_proxy(remote):
        real = (request.META.get('HTTP_X_REAL_IP') or '').strip()
        try:
            return str(ipaddress.ip_address(real))
        except ValueError:
            return remote
    return remote


def _from_trusted_proxy(remote):
    from django.conf import settings
    try:
        addr = ipaddress.ip_address(remote)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(net, strict=False) for net in settings.TRUSTED_PROXY_CIDRS)


def log_action(action, request=None, user=None, **metadata):
    clean = {k: v for k, v in metadata.items() if k.lower() not in FORBIDDEN_KEYS}
    if user is None and request is not None and getattr(request, 'user', None) \
            and request.user.is_authenticated:
        user = request.user
    account = getattr(request, 'account', None) if request is not None else None
    actor = account if (account is not None and getattr(account, 'pk', None)
                        and (user is None or account.pk != user.pk)) else None
    return AuditLog.objects.create(
        user=user if (user is not None and user.pk) else None,
        actor=actor,
        action=action,
        ip_address=client_ip(request),
        user_agent=(request.META.get('HTTP_USER_AGENT', '')[:255] if request else ''),
        metadata=clean,
    )
