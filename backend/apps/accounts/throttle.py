"""Stage 16 — sign-in throttling based on recorded failures (no extra storage).

Failures are counted per account (keyed by an HMAC of the e-mail, never the e-mail itself) and per
client IP over 15 minutes. Blocked attempts are refused with a generic message before the password
is checked, so the response does not reveal whether the account exists.
"""

import datetime
import hashlib
import hmac

from django.conf import settings
from django.utils import timezone

WINDOW = datetime.timedelta(minutes=15)


def account_key(email):
    email = (email or '').strip().lower()
    return hmac.new(settings.SECRET_KEY.encode(), email.encode(), hashlib.sha256).hexdigest()[:24] if email else ''


def login_blocked(request, email):
    from apps.core.audit import client_ip, log_action
    from apps.core.models import AuditLog
    since = timezone.now() - WINDOW
    failed = AuditLog.objects.filter(action=AuditLog.Action.LOGIN_FAILED, created_at__gte=since)
    key = account_key(email)
    ip = client_ip(request)
    blocked = bool(key) and failed.filter(metadata__account_key=key).count() >= settings.LOGIN_MAX_FAILURES_PER_ACCOUNT
    blocked = blocked or (ip is not None and failed.filter(ip_address=ip).count() >= settings.LOGIN_MAX_FAILURES_PER_IP)
    if blocked:
        log_action(AuditLog.Action.LOGIN_THROTTLED, request=request, account_key=key)
    return blocked
