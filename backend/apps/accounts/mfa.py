"""Stage 16 — TOTP multi-factor authentication (RFC 6238, SHA-1, 30 s, 6 digits).

* Secrets: 160 random bits, encrypted with Fernet using MFA_ENCRYPTION_KEYS (MultiFernet: the first
  key encrypts, all keys decrypt → rotation). In DEBUG without keys a development key is derived
  from SECRET_KEY; production refuses to start without dedicated keys.
* Replay protection: a code's time step must be newer than the last accepted step.
* Recovery codes: 10 one-time codes, stored as SHA-256 hashes, shown once.
* Rate limit: MFA_MAX_FAILURES wrong codes per account per 15 minutes.
* Secrets and codes are never logged or sent anywhere; QR codes are rendered locally as SVG.
"""

import base64
import datetime
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import transaction
from django.utils import timezone

STEP = 30
DIGITS = 6
WINDOW = 1                     # accept the previous/next step for clock drift
SESSION_VERIFIED = 'mfa_verified_at'
SESSION_PENDING = 'mfa_pending_user'


class MFAError(Exception):
    pass


# ---------------------------------------------------------------- encryption
def _fernet():
    keys = list(getattr(settings, 'MFA_ENCRYPTION_KEYS', []) or [])
    if not keys:
        raise MFAError('MFA_ENCRYPTION_KEYS is not configured.')
    return MultiFernet([Fernet(k.encode() if isinstance(k, str) else k) for k in keys])


def encrypt(secret):
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token):
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise MFAError('MFA secret cannot be decrypted (wrong or rotated-out key).') from exc


def rotate_all():
    """Re-encrypt every secret with the current (first) key. Used after adding a new key."""
    from .models import MFADevice
    f = _fernet()
    n = 0
    for device in MFADevice.objects.all():
        MFADevice.objects.filter(pk=device.pk).update(secret_encrypted=f.rotate(device.secret_encrypted.encode()).decode())
        n += 1
    return n


# ---------------------------------------------------------------- TOTP
def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')


def _hotp(secret, counter):
    key = base64.b32decode(secret + '=' * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(code).zfill(DIGITS)


def current_step(now=None):
    return int((now if now is not None else time.time()) // STEP)


def code_for(secret, step):
    return _hotp(secret, step)


def match_step(secret, code, now=None):
    """The matching time step, or None. Constant-time comparison."""
    code = ''.join(ch for ch in (code or '') if ch.isdigit())
    if len(code) != DIGITS:
        return None
    step = current_step(now)
    for candidate in range(step - WINDOW, step + WINDOW + 1):
        if hmac.compare_digest(_hotp(secret, candidate), code):
            return candidate
    return None


def otpauth_uri(secret, account):
    label = urllib.parse.quote(f'{settings.MFA_ISSUER}:{account}')
    query = urllib.parse.urlencode({'secret': secret, 'issuer': settings.MFA_ISSUER, 'digits': DIGITS,
                                    'period': STEP, 'algorithm': 'SHA1'})
    return f'otpauth://totp/{label}?{query}'


def qr_svg(data):
    """SVG QR code generated locally (never sent to an external QR service)."""
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    return img.to_string(encoding='unicode')


# ---------------------------------------------------------------- recovery codes
def _hash_code(code):
    normalized = ''.join(ch for ch in (code or '').lower() if ch.isalnum())
    return hashlib.sha256(normalized.encode()).hexdigest()


def new_recovery_codes(user, count=10):
    from .models import MFARecoveryCode
    alphabet = 'abcdefghjkmnpqrstuvwxyz23456789'
    codes = ['-'.join(''.join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3)) for _ in range(count)]
    with transaction.atomic():
        MFARecoveryCode.objects.filter(user=user).delete()
        MFARecoveryCode.objects.bulk_create([MFARecoveryCode(user=user, code_hash=_hash_code(c)) for c in codes])
    return codes


def use_recovery_code(user, code):
    from .models import MFARecoveryCode
    return MFARecoveryCode.objects.filter(user=user, code_hash=_hash_code(code), used_at__isnull=True).update(
        used_at=timezone.now()) == 1


def remaining_recovery_codes(user):
    from .models import MFARecoveryCode
    return MFARecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


# ---------------------------------------------------------------- devices
def device_for(user):
    from .models import MFADevice
    if user is None or not getattr(user, 'pk', None):
        return None
    return MFADevice.objects.filter(user_id=user.pk).first()


def has_mfa(user):
    device = device_for(user)
    return bool(device and device.is_active)


def start_enrollment(user):
    """Create (or replace an unconfirmed) device; returns the plain secret for display only."""
    from .models import MFADevice
    device = device_for(user)
    if device and device.is_active:
        raise MFAError('MFA is already enabled.')
    secret = new_secret()
    MFADevice.objects.update_or_create(user=user, defaults={'secret_encrypted': encrypt(secret), 'confirmed_at': None,
                                                            'last_step': 0})
    return secret


def failures(user):
    from apps.core.models import AuditLog
    since = timezone.now() - datetime.timedelta(minutes=15)
    return AuditLog.objects.filter(user=user, action=AuditLog.Action.MFA_FAILED, created_at__gte=since).count()


def verify(user, code, request=None, *, allow_recovery=True, enrolling=False):
    """Check a TOTP (or recovery) code. Records failures; enforces rate limit and replay protection.
    Returns 'totp' or 'recovery'. Raises MFAError."""
    from apps.core.audit import log_action
    from apps.core.models import AuditLog

    from .models import MFADevice
    if failures(user) >= settings.MFA_MAX_FAILURES:
        raise MFAError('locked')
    device = device_for(user)
    if device is None or (not enrolling and not device.is_active):
        raise MFAError('no_device')
    step = match_step(decrypt(device.secret_encrypted), code)
    if step is not None:
        # atomic conditional update = replay protection even under concurrency
        if MFADevice.objects.filter(pk=device.pk, last_step__lt=step).update(last_step=step) == 1:
            return 'totp'
        log_action(AuditLog.Action.MFA_FAILED, request=request, user=user, reason='replay')
        raise MFAError('invalid')
    if allow_recovery and not enrolling and use_recovery_code(user, code):
        log_action(AuditLog.Action.MFA_RECOVERY_USED, request=request, user=user,
                   remaining=remaining_recovery_codes(user))
        return 'recovery'
    log_action(AuditLog.Action.MFA_FAILED, request=request, user=user, reason='invalid')
    raise MFAError('invalid')


def confirm_enrollment(user, code, request=None):
    from apps.core.audit import log_action
    from apps.core.models import AuditLog

    from .models import MFADevice
    verify(user, code, request, allow_recovery=False, enrolling=True)
    MFADevice.objects.filter(user=user).update(confirmed_at=timezone.now())
    codes = new_recovery_codes(user)
    log_action(AuditLog.Action.MFA_CHANGE, request=request, user=user, step='enabled')
    return codes


def disable(user, request=None):
    from apps.core.audit import log_action
    from apps.core.models import AuditLog

    from .models import MFADevice, MFARecoveryCode
    with transaction.atomic():
        MFADevice.objects.filter(user=user).delete()
        MFARecoveryCode.objects.filter(user=user).delete()
    log_action(AuditLog.Action.MFA_CHANGE, request=request, user=user, step='disabled')


# ---------------------------------------------------------------- sessions
def mark_verified(request):
    """After a successful code: new session key (anti-fixation) and the verification time."""
    request.session.cycle_key()
    request.session[SESSION_VERIFIED] = int(time.time())
    request.session.pop(SESSION_PENDING, None)


def session_verified_at(request):
    value = request.session.get(SESSION_VERIFIED)
    return int(value) if isinstance(value, (int, float)) else None


def revoke_other_sessions(user, keep_key=None):
    """End every session of ``user`` except ``keep_key`` (after MFA changes)."""
    from django.contrib.sessions.models import Session
    removed = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if session.session_key == keep_key:
            continue
        try:
            data = session.get_decoded()
        except Exception:
            continue
        if str(data.get('_auth_user_id')) == str(user.pk):
            session.delete()
            removed += 1
    return removed
