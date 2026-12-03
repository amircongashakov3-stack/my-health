"""Test helpers (synthetic data only): complete REAL MFA enrollment + verification for a client."""

from django.test import Client

from . import mfa


def enroll(user):
    secret = mfa.start_enrollment(user)
    step = mfa.current_step()
    mfa.confirm_enrollment(user, mfa.code_for(secret, step))
    return secret, step


def mfa_ready(client, user):
    """Enrol ``user`` (if needed) and pass the verification page with a fresh code on ``client``."""
    from .models import MFADevice
    device = mfa.device_for(user)
    secret = mfa.decrypt(device.secret_encrypted) if (device and device.is_active) else enroll(user)[0]
    step = mfa.current_step()
    # Test setup only: several clients of the same user may verify within one 30-second window, so
    # the replay marker is moved just before the current step (replay protection itself is tested).
    MFADevice.objects.filter(user=user).update(last_step=step - 1)
    response = client.post('/accounts/mfa/verify/', {'code': mfa.code_for(secret, step)})
    assert response.status_code == 302, response.status_code
    return client


def verified_client(user, **kwargs):
    client = Client(**kwargs)
    client.force_login(user)
    return mfa_ready(client, user)
