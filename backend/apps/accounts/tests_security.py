"""Stage 16 — MFA, authentication/session hardening, uploads, headers, exports, CSV, URL inventory.
Synthetic data only; run with outbound network blocked."""

import datetime
import io
import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from apps.core.models import AuditLog

from . import mfa
from .models import MFADevice, MFARecoveryCode
from .testing import enroll, mfa_ready, verified_client

User = get_user_model()
PASSWORD = 'Synthetic-Stage16-Pass!'


def make_user(email, **extra):
    return User.objects.create_user(email=email, password=PASSWORD, first_name='Syn', last_name='Thetic', **extra)


def login(email, password=PASSWORD, client=None):
    c = client or Client()
    return c, c.post('/accounts/login/', {'username': email, 'password': password})


class TotpTests(TestCase):
    def test_rfc6238_vector_and_window(self):
        secret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'           # RFC 6238 SHA-1 seed "12345678901234567890"
        self.assertEqual(mfa._hotp(secret, 59 // 30), '287082')
        self.assertEqual(mfa._hotp(secret, 1111111109 // 30), '081804')
        step = mfa.current_step(1111111109)
        self.assertEqual(mfa.match_step(secret, '081804', now=1111111109), step)
        self.assertIsNone(mfa.match_step(secret, '000000', now=1111111109))
        self.assertIsNone(mfa.match_step(secret, 'abc', now=1111111109))

    def test_secret_encrypted_at_rest_and_key_rotation(self):
        user = make_user('enc@example.test')
        secret = mfa.start_enrollment(user)
        stored = MFADevice.objects.get(user=user).secret_encrypted
        self.assertNotIn(secret, stored)
        self.assertEqual(mfa.decrypt(stored), secret)
        from cryptography.fernet import Fernet
        from django.conf import settings
        new_key = Fernet.generate_key().decode()
        with override_settings(MFA_ENCRYPTION_KEYS=[new_key] + list(settings.MFA_ENCRYPTION_KEYS)):
            self.assertEqual(mfa.rotate_all(), 1)
            self.assertEqual(mfa.decrypt(MFADevice.objects.get(user=user).secret_encrypted), secret)
        with override_settings(MFA_ENCRYPTION_KEYS=[Fernet.generate_key().decode()]):
            with self.assertRaises(mfa.MFAError):
                mfa.decrypt(MFADevice.objects.get(user=user).secret_encrypted)


class MfaFlowTests(TestCase):
    def setUp(self):
        self.user = make_user('mfa@example.test')

    def test_enrollment_page_qr_local_and_codes_hashed(self):
        c = Client()
        c.force_login(self.user)
        page = c.get('/accounts/mfa/setup/')
        self.assertContains(page, '<svg')
        self.assertNotContains(page, 'chart.googleapis')
        self.assertNotContains(page, 'api.qrserver')
        secret = mfa.decrypt(MFADevice.objects.get(user=self.user).secret_encrypted)
        r = c.post('/accounts/mfa/setup/', {'code': mfa.code_for(secret, mfa.current_step())})
        codes = re.findall(r'<li>([a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4})</li>', r.content.decode())
        self.assertEqual(len(codes), 10)
        self.assertTrue(mfa.has_mfa(self.user))
        stored = list(MFARecoveryCode.objects.filter(user=self.user).values_list('code_hash', flat=True))
        self.assertTrue(all(len(h) == 64 for h in stored))
        self.assertFalse(any(code.replace('-', '') in h for code in codes for h in stored))
        self.assertFalse(AuditLog.objects.filter(metadata__icontains=secret).exists())

    def test_login_requires_second_factor_replay_and_recovery(self):
        secret, step = enroll(self.user)
        c, r = login('mfa@example.test')
        self.assertRedirects(r, '/accounts/mfa/verify/', fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', c.session)                     # not signed in yet
        self.assertEqual(c.get('/app/').status_code, 302)
        self.assertEqual(c.get('/api/v1/accounts/me/').status_code, 403)
        # replay of the code already used for enrollment is refused
        self.assertEqual(c.post('/accounts/mfa/verify/', {'code': mfa.code_for(secret, step)}).status_code, 200)
        self.assertNotIn('_auth_user_id', c.session)
        r = c.post('/accounts/mfa/verify/', {'code': mfa.code_for(secret, step + 1)})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get('/app/').status_code, 200)
        # recovery code works once
        codes = mfa.new_recovery_codes(self.user)
        c2, _ = login('mfa@example.test')
        self.assertEqual(c2.post('/accounts/mfa/verify/', {'code': codes[0].upper()}).status_code, 302)
        c3, _ = login('mfa@example.test')
        self.assertEqual(c3.post('/accounts/mfa/verify/', {'code': codes[0]}).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='mfa_recovery_used').exists())

    def test_rate_limit_and_session_rotation(self):
        secret, step = enroll(self.user)
        c, _ = login('mfa@example.test')
        before = c.session.session_key
        for _ in range(5):
            c.post('/accounts/mfa/verify/', {'code': '000000'})
        r = c.post('/accounts/mfa/verify/', {'code': mfa.code_for(secret, step + 1)})
        self.assertEqual(r.status_code, 200)                               # locked even with a right code
        self.assertNotIn('_auth_user_id', c.session)
        AuditLog.objects.filter(action='mfa_failed').update(created_at=timezone.now() - datetime.timedelta(hours=1))
        c.post('/accounts/mfa/verify/', {'code': mfa.code_for(secret, step + 1)})
        self.assertIn('_auth_user_id', c.session)
        self.assertNotEqual(before, c.session.session_key)

    def test_force_login_session_without_verification_is_blocked(self):
        enroll(self.user)
        c = Client()
        c.force_login(self.user)                                            # e.g. another login path
        self.assertEqual(c.get('/app/').status_code, 302)
        self.assertEqual(c.get('/api/v1/health/measurements/').json()['code'], 'mfa_required')

    def test_disable_requires_password_and_code_and_ends_other_sessions(self):
        secret, step = enroll(self.user)
        other, _ = login('mfa@example.test')
        mfa_ready(other, self.user)
        c = verified_client(self.user)
        r = c.post('/accounts/mfa/setup/', {'action': 'disable', 'password': 'wrong', 'code': '1'})
        self.assertTrue(mfa.has_mfa(self.user))
        device = MFADevice.objects.get(user=self.user)
        code = mfa.code_for(mfa.decrypt(device.secret_encrypted), device.last_step + 1)
        c.post('/accounts/mfa/setup/', {'action': 'disable', 'password': PASSWORD, 'code': code})
        self.assertFalse(mfa.has_mfa(self.user))
        self.assertEqual(other.get('/app/').status_code, 302)               # other session ended
        self.assertEqual(c.get('/app/').status_code, 200)


class AdminMfaEnforcementTests(TestCase):
    def setUp(self):
        from apps.platform_admin import rbac
        rbac.sync_groups()
        self.su = make_user('root16@example.test', is_superuser=True, is_staff=True)
        self.analyst = make_user('an16@example.test')
        self.analyst.groups.add(Group.objects.get(name=rbac.group_name('analyst')))

    def test_admin_routes_need_enrollment_and_recent_verification(self):
        for user in (self.su, self.analyst):
            c = Client()
            c.force_login(user)
            r = c.get('/management/')
            self.assertTrue(r['Location'].startswith('/accounts/mfa/setup/'))
            self.assertEqual(c.get('/api/v1/management/overview/').json()['code'], 'mfa_enrollment_required')
        r = Client()
        r.force_login(self.su)
        self.assertTrue(r.get('/admin/').status_code in (302,) and 'mfa' in r.get('/admin/')['Location'])
        c = verified_client(self.su)
        self.assertEqual(c.get('/management/').status_code, 200)
        self.assertEqual(c.get('/admin/').status_code, 200)
        session = c.session
        session[mfa.SESSION_VERIFIED] = session[mfa.SESSION_VERIFIED] - 9 * 3600     # stale verification
        session.save()
        self.assertIn('/accounts/mfa/verify/', c.get('/management/')['Location'])
        self.assertEqual(c.get('/app/').status_code, 200)                   # ordinary pages still work

    def test_django_admin_login_cannot_skip_mfa(self):
        enroll(self.su)
        c = Client()
        c.post('/admin/login/', {'username': 'root16@example.test', 'password': PASSWORD})
        self.assertNotEqual(c.get('/admin/').status_code, 200)
        self.assertNotEqual(c.get('/admin/accounts/user/').status_code, 200)

    def test_django_admin_cannot_change_roles_or_status(self):
        target = make_user('t16@example.test')
        c = verified_client(self.su)
        page = c.get(f'/admin/accounts/user/{target.pk}/change/')
        c.post(f'/admin/accounts/user/{target.pk}/change/', {
            'first_name': 'X', 'last_name': 'Y', 'language': 'en', 'timezone': 'UTC', 'is_superuser': 'on',
            'is_staff': 'on', 'is_active': ''})
        target.refresh_from_db()
        self.assertFalse(target.is_superuser or target.is_staff)
        self.assertTrue(target.is_active)
        self.assertNotContains(page, 'pbkdf2')


class LoginHardeningTests(TestCase):
    def setUp(self):
        self.user = make_user('login16@example.test')

    def test_throttle_per_account_generic_and_no_enumeration(self):
        for _ in range(5):
            login('login16@example.test', 'wrong')
        _, r = login('login16@example.test')                                # right password, still blocked
        self.assertContains(r, 'Too many sign-in attempts')
        _, unknown = login('nobody@example.test', 'wrong')
        self.assertContains(unknown, 'Incorrect email or password.')
        self.assertFalse(AuditLog.objects.filter(metadata__icontains='login16@example.test').exists())
        self.assertTrue(AuditLog.objects.filter(action='login_throttled').exists())

    def test_session_fixation_and_suspension(self):
        c = Client()
        c.get('/accounts/login/')
        c.cookies['sessionid'] = 'attacker-chosen-session'
        c.post('/accounts/login/', {'username': 'login16@example.test', 'password': PASSWORD})
        self.assertNotEqual(c.cookies['sessionid'].value, 'attacker-chosen-session')
        self.assertEqual(c.get('/app/').status_code, 200)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(c.get('/app/').status_code, 302)
        User.objects.filter(pk=self.user.pk).update(is_active=True)
        self.assertEqual(c.get('/api/v1/accounts/me/').status_code, 403)    # session was flushed


class HeadersAndUploadTests(TestCase):
    def test_security_headers(self):
        r = Client().get('/')
        csp = r['Content-Security-Policy']
        for part in ("default-src 'self'", "object-src 'none'", "frame-ancestors 'none'", "base-uri 'self'"):
            self.assertIn(part, csp)
        self.assertNotIn("'unsafe-eval'", csp)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", csp)
        self.assertEqual(r['X-Frame-Options'], 'DENY')
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')
        self.assertIn('camera=()', r['Permissions-Policy'])
        c = Client()
        c.force_login(make_user('hdr@example.test'))
        self.assertIn('no-store', c.get('/app/')['Cache-Control'])
        self.assertIn('no-store', c.get('/api/v1/accounts/me/')['Cache-Control'])

    def test_avatar_metadata_stripped_and_bombs_refused(self):
        from PIL import Image
        img = Image.new('RGB', (300, 300), 'red')
        exif = Image.Exif()
        exif[0x010F] = 'SyntheticCameraMaker'
        exif[0x0132] = '2026:01:01 10:00:00'
        buf = io.BytesIO()
        img.save(buf, 'JPEG', exif=exif.tobytes())
        self.assertIn(b'SyntheticCameraMaker', buf.getvalue())
        from .validators import sanitize_avatar
        clean = sanitize_avatar(SimpleUploadedFile('a.jpg', buf.getvalue(), content_type='image/jpeg'))
        data = clean.read()
        self.assertNotIn(b'SyntheticCameraMaker', data)
        self.assertFalse(Image.open(io.BytesIO(data)).getexif())
        big = io.BytesIO()
        Image.new('1', (8000, 8000)).save(big, 'PNG')
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            sanitize_avatar(SimpleUploadedFile('b.png', big.getvalue(), content_type='image/png'))

    def test_prescription_upload_rejects_spoofed_type(self):
        from apps.prescriptions.validators import check_upload as validate_document
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            validate_document(SimpleUploadedFile('x.pdf', b'<html><script>alert(1)</script>', content_type='application/pdf'))
        with self.assertRaises(ValidationError):
            validate_document(SimpleUploadedFile('../../etc/passwd.png', b'\x89PNG\r\n\x1a\nbroken',
                                                 content_type='image/png'))


class CsvAndExportTests(TestCase):
    def test_csv_injection_variants(self):
        from apps.analytics.csv_export import safe
        for evil in ('=1+1', ' =cmd|"/c calc"!A0', '\t=x', '＝HYPERLINK("x")', ' +x', '@SUM(A1)', '－1+2'):
            self.assertTrue(str(safe(evil)).startswith("'"), evil)
        for value in ('-5.2', '120', '5,6', 3.5, 'Glucose'):
            self.assertEqual(safe(value), value)

    def test_family_export_permission(self):
        from apps.family import services as family
        from apps.family.models import FamilyAccess
        from apps.family.tests import add_child, share
        from apps.health.models import Measurement
        owner, viewer, editor = make_user('own16@example.test'), make_user('vw16@example.test'), make_user('ed16@example.test')
        child = add_child(owner)
        Measurement.objects.create(user=child.profile_user, kind='blood_pressure', value=Decimal('110'),
                                   value2=Decimal('70'), measured_at=timezone.now() - datetime.timedelta(days=1))
        share(owner, child, viewer, 'viewer')
        ed_access = share(owner, child, editor, 'editor')
        self.assertFalse(FamilyAccess.objects.filter(member=child).exclude(role='owner').filter(can_export=True).exists())

        def export_status(user):
            c = Client()
            c.force_login(user)
            s = c.session
            s['family_profile_id'] = child.pk
            s.save()
            return (c.get('/app/analytics/export/blood-pressure.csv').status_code,
                    c.get('/api/v1/analytics/export/blood-pressure/', HTTP_X_PROFILE_ID=str(child.pk)).status_code,
                    c.get('/app/analytics/report/pdf/?sections=blood_pressure').status_code)
        self.assertEqual(export_status(viewer), (403, 403, 403))
        self.assertEqual(export_status(editor)[:2], (403, 403))
        self.assertEqual(export_status(owner)[:2], (200, 200))
        with self.assertRaises(Exception):
            family.set_export_permission(editor, ed_access, True)            # grantee cannot grant itself
        family.set_export_permission(owner, ed_access, True)
        self.assertEqual(export_status(editor)[:2], (200, 200))
        family.set_export_permission(owner, ed_access, False)
        self.assertEqual(export_status(editor)[:2], (403, 403))              # revocation immediate
        self.assertTrue(AuditLog.objects.filter(action='export_permission').exists())
        self.assertTrue(AuditLog.objects.filter(action='export_denied').exists())


class InventoryTests(TestCase):
    PUBLIC = re.compile(r'^/($|accounts/(login|register|password-reset|reset)|i18n/|jsi18n/|api/v1/status/|'
                        r'api/v1/accounts/(register|countries|cities)|admin/login|accounts/mfa/verify)')

    def _patterns(self, resolver=None, prefix=''):
        for p in (resolver or get_resolver()).url_patterns:
            if isinstance(p, URLResolver):
                yield from self._patterns(p, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                yield prefix + str(p.pattern)

    def test_every_non_public_url_refuses_anonymous_users(self):
        leaked = []
        for raw in self._patterns():
            path = '/' + re.sub(r'<int:[^>]+>', '1', re.sub(r'<(str|slug|uuid|path):[^>]+>|<[^>]+>', 'x', raw))
            path = path.replace('^', '').replace('$', '').replace('\\', '')
            if '(?P' in path or self.PUBLIC.match(path) or path.startswith('/static'):
                continue
            status = Client().get(path).status_code
            if status == 200:
                leaked.append(path)
        self.assertEqual(leaked, [], leaked)

    def test_audit_retention_requires_confirmation(self):
        from apps.core.audit import log_action
        e = log_action(AuditLog.Action.LOGIN, user=None)
        AuditLog.objects.filter(pk=e.pk).update(created_at=timezone.now() - datetime.timedelta(days=800))
        out = io.StringIO()
        call_command('prune_audit_log', '--days', '730', stdout=out)
        self.assertTrue(AuditLog.objects.filter(pk=e.pk).exists())
        call_command('prune_audit_log', '--days', '730', '--confirm', stdout=out)
        self.assertFalse(AuditLog.objects.filter(pk=e.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action='audit_pruned').exists())
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('prune_audit_log', '--days', '30', '--confirm', stdout=out)
