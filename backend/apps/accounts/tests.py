"""Stage 2 — accounts: registration, sign-in, password reset, profile,
API and audit log. All data here is synthetic test data."""

import datetime
import atexit
import io
import re
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APIClient

from apps.core.models import AuditLog

from .models import City, Country

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
TMP_MEDIA = tempfile.mkdtemp(prefix='myhealth-test-media-')
atexit.register(shutil.rmtree, TMP_MEDIA, True)  # files are not rolled back with the DB


def make_user(email='anna@example.test', password=PASSWORD, **extra):
    extra.setdefault('first_name', 'Anna')
    extra.setdefault('last_name', 'Tester')
    return User.objects.create_user(email=email, password=password, **extra)


def png_file(name='photo.png', size=(40, 40), fmt='PNG'):
    buffer = io.BytesIO()
    Image.new('RGB', size, (31, 111, 209)).save(buffer, fmt)
    content_type = 'image/png' if fmt == 'PNG' else f'image/{fmt.lower()}'
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=content_type)


def audit_text():
    """All audit rows serialised as text, to search for leaked secrets."""
    return ' '.join(f'{a.action} {a.metadata} {a.user_agent}' for a in AuditLog.objects.all())


class UserModelTests(TestCase):
    def test_email_is_normalised_and_username_generated(self):
        user = make_user(email='Anna@Example.TEST')
        self.assertEqual(user.email, 'anna@example.test')
        self.assertTrue(user.username)
        self.assertTrue(user.check_password(PASSWORD))

    def test_seeded_reference_data_exists(self):
        self.assertTrue(Country.objects.filter(code='TJ').exists())
        self.assertTrue(City.objects.filter(name='Dushanbe', country__code='TJ').exists())


class RegistrationWebTests(TestCase):
    url = reverse('accounts:register')

    def data(self, **overrides):
        data = {'first_name': 'Anna', 'last_name': 'Tester', 'email': 'anna@example.test',
                'password1': PASSWORD, 'password2': PASSWORD}
        data.update(overrides)
        return data

    def test_register_creates_user_logs_in_and_audits(self):
        response = self.client.post(self.url, self.data())
        self.assertRedirects(response, reverse('accounts:register_verify'))
        self.assertFalse(User.objects.exists())                       # nothing is created before the email code
        code = re.search(r'\b(\d{6})\b', mail.outbox[0].body).group(1)
        response = self.client.post(reverse('accounts:register_verify'), {'kod': code})
        self.assertRedirects(response, reverse('core:dashboard'))
        user = User.objects.get(email='anna@example.test')
        self.assertEqual(user.first_name, 'Anna')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)
        self.assertTrue(AuditLog.objects.filter(user=user, action='register').exists())
        self.assertTrue(AuditLog.objects.filter(user=user, action='login').exists())
        self.assertNotIn(PASSWORD, audit_text())

    def test_duplicate_email_is_rejected_case_insensitively(self):
        make_user()
        response = self.client.post(self.url, self.data(email='ANNA@example.test'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already exists')
        self.assertEqual(User.objects.count(), 1)

    def test_weak_password_is_rejected(self):
        response = self.client.post(self.url, self.data(password1='12345678', password2='12345678'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.exists())
        self.assertTrue(response.context['form'].errors['password1'])

    def test_password_similar_to_email_is_rejected(self):
        response = self.client.post(self.url, self.data(
            email='lanternharbor@example.test',
            password1='lanternharbor1', password2='lanternharbor1'))
        self.assertFalse(User.objects.exists())
        self.assertIn('password1', response.context['form'].errors)

    def test_password_mismatch_is_rejected(self):
        response = self.client.post(self.url, self.data(password2=PASSWORD + 'x'))
        self.assertContains(response, 'do not match')
        self.assertFalse(User.objects.exists())

    def test_names_are_required(self):
        response = self.client.post(self.url, self.data(first_name='', last_name=''))
        self.assertFalse(User.objects.exists())
        self.assertIn('first_name', response.context['form'].errors)

    def test_registration_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(self.url, self.data())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.exists())

    def test_signed_in_user_is_redirected_away(self):
        self.client.force_login(make_user())
        self.assertRedirects(self.client.get(self.url), reverse('core:dashboard'))


class LoginLogoutTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_login_with_email_any_case(self):
        response = self.client.post(reverse('accounts:login'),
                                    {'username': 'ANNA@example.test', 'password': PASSWORD})
        self.assertRedirects(response, reverse('core:dashboard'))
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='login').exists())

    def test_without_remember_me_session_ends_with_browser(self):
        self.client.post(reverse('accounts:login'),
                         {'username': 'anna@example.test', 'password': PASSWORD})
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_with_remember_me_session_persists(self):
        self.client.post(reverse('accounts:login'),
                         {'username': 'anna@example.test', 'password': PASSWORD, 'remember_me': 'on'})
        self.assertFalse(self.client.session.get_expire_at_browser_close())

    def test_wrong_password_shows_generic_error_and_audits(self):
        response = self.client.post(reverse('accounts:login'),
                                    {'username': 'anna@example.test', 'password': 'wrong-one'})
        self.assertContains(response, 'Incorrect email or password.')
        self.assertNotIn('_auth_user_id', self.client.session)
        failed = AuditLog.objects.get(action='login_failed')
        self.assertIsNone(failed.user)
        self.assertNotIn('wrong-one', audit_text())
        self.assertNotIn('anna@example.test', audit_text())

    def test_logout_requires_post(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('accounts:logout')).status_code, 405)
        response = self.client.post(reverse('accounts:logout'))
        self.assertRedirects(response, reverse('core:landing'))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='logout').exists())


class ProtectedPagesTests(TestCase):
    protected = ['core:dashboard', 'accounts:profile', 'accounts:settings']

    def test_anonymous_users_are_redirected_to_login(self):
        for name in self.protected:
            url = reverse(name)
            response = self.client.get(url)
            self.assertRedirects(response, f"{reverse('accounts:login')}?next={url}")
        url = reverse('core:section', args=['medicines'])
        self.assertRedirects(self.client.get(url), f"{reverse('accounts:login')}?next={url}")

    def test_signed_in_user_sees_pages(self):
        self.client.force_login(make_user())
        for name in self.protected:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_placeholder_sections_are_marked_coming_soon(self):
        self.client.force_login(make_user())
        response = self.client.get(reverse('core:section', args=['emergency']))   # 'family' became a real module in Stage 9
        self.assertContains(response, 'Coming soon')
        self.assertEqual(self.client.get('/app/not-a-section/').status_code, 404)

    def test_dashboard_shows_only_real_account_data(self):
        user = make_user(country=Country.objects.get(code='TJ'))
        self.client.force_login(user)
        response = self.client.get(reverse('core:dashboard'))
        self.assertContains(response, 'anna@example.test')
        self.assertContains(response, 'Tajikistan')
        self.assertContains(response, 'Set your city')


class PasswordResetTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_reset_email_sent_for_existing_account(self):
        response = self.client.post(reverse('accounts:password_reset'),
                                    {'email': 'anna@example.test'})
        self.assertRedirects(response, reverse('accounts:password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/accounts/reset/', mail.outbox[0].body)

    def test_same_response_for_unknown_email(self):
        known = self.client.post(reverse('accounts:password_reset'), {'email': 'anna@example.test'})
        unknown = self.client.post(reverse('accounts:password_reset'), {'email': 'nobody@example.test'})
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known['Location'], unknown['Location'])
        self.assertEqual(len(mail.outbox), 1)  # only the real account got mail
        self.assertNotIn('nobody@example.test', audit_text())

    def test_full_reset_flow_and_audit_has_no_token(self):
        self.client.post(reverse('accounts:password_reset'), {'email': 'anna@example.test'})
        link = re.search(r'https?://[^/]+(/accounts/reset/\S+)', mail.outbox[0].body).group(1)
        token = link.rstrip('/').split('/')[-1]
        response = self.client.get(link, follow=True)  # Django redirects to set-password URL
        self.assertTrue(response.context['validlink'])
        new_password = 'Quiet-Meadow-River-77'
        response = self.client.post(response.redirect_chain[-1][0], {
            'new_password1': new_password, 'new_password2': new_password})
        self.assertRedirects(response, reverse('accounts:password_reset_complete'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new_password))
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='password_reset_request').exists())
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='password_reset_complete').exists())
        text = audit_text()
        self.assertNotIn(token, text)
        self.assertNotIn(new_password, text)

    def test_invalid_link_is_rejected(self):
        response = self.client.get('/accounts/reset/MQ/invalid-token/')
        self.assertFalse(response.context['validlink'])


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class ProfileTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.tj = Country.objects.get(code='TJ')
        self.dushanbe = City.objects.get(name='Dushanbe')
        self.berlin = City.objects.get(name='Berlin')

    def data(self, **overrides):
        data = {'first_name': 'Anna', 'last_name': 'Tester', 'birth_date': '1990-05-01',
                'country': self.tj.pk, 'city': self.dushanbe.pk, 'language': 'ru',
                'timezone': 'Asia/Dushanbe'}
        data.update(overrides)
        return data

    def test_profile_update_saves_and_audits_field_names_only(self):
        response = self.client.post(reverse('accounts:profile'), self.data())
        self.assertRedirects(response, reverse('accounts:profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.city, self.dushanbe)
        self.assertEqual(self.user.birth_date, datetime.date(1990, 5, 1))
        self.assertEqual(self.user.timezone, 'Asia/Dushanbe')
        entry = AuditLog.objects.get(action='profile_update')
        self.assertIn('city', entry.metadata['fields'])
        self.assertNotIn('1990', str(entry.metadata))  # values are never logged

    def test_city_must_match_country(self):
        response = self.client.post(reverse('accounts:profile'), self.data(city=self.berlin.pk))
        self.assertEqual(response.status_code, 200)
        self.assertIn('city', response.context['form'].errors)

    def test_future_birth_date_rejected(self):
        future = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
        response = self.client.post(reverse('accounts:profile'), self.data(birth_date=future))
        self.assertIn('birth_date', response.context['form'].errors)

    def test_invalid_timezone_rejected(self):
        response = self.client.post(reverse('accounts:profile'), self.data(timezone='Mars/Base'))
        self.assertIn('timezone', response.context['form'].errors)

    def test_avatar_upload_and_replace(self):
        self.client.post(reverse('accounts:profile'), {**self.data(), 'avatar': png_file()})
        self.user.refresh_from_db()
        first = self.user.avatar.name
        self.assertTrue(first.startswith('avatars/') and first.endswith('.png'))
        self.assertNotIn('photo', first)  # random file name
        self.client.post(reverse('accounts:profile'), {**self.data(), 'avatar': png_file('b.png')})
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.avatar.name, first)
        self.assertFalse(self.user.avatar.storage.exists(first))  # old file removed

    def test_non_image_upload_rejected(self):
        fake = SimpleUploadedFile('photo.png', b'not really an image', content_type='image/png')
        response = self.client.post(reverse('accounts:profile'), {**self.data(), 'avatar': fake})
        self.assertIn('avatar', response.context['form'].errors)

    def test_disallowed_image_format_rejected(self):
        response = self.client.post(reverse('accounts:profile'),
                                    {**self.data(), 'avatar': png_file('a.gif', fmt='GIF')})
        self.assertIn('avatar', response.context['form'].errors)

    def test_settings_password_change_keeps_session(self):
        new_password = 'Silver-Canyon-Breeze-19'
        response = self.client.post(reverse('accounts:settings'), {
            'old_password': PASSWORD, 'new_password1': new_password, 'new_password2': new_password})
        self.assertRedirects(response, reverse('accounts:settings'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new_password))
        self.assertEqual(self.client.get(reverse('core:dashboard')).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(user=self.user, action='password_change').exists())


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class AccountsAPITests(TestCase):
    def setUp(self):
        self.api = APIClient()

    def register_payload(self, **overrides):
        data = {'email': 'api@example.test', 'first_name': 'Api', 'last_name': 'Tester',
                'password': PASSWORD, 'password_confirm': PASSWORD}
        data.update(overrides)
        return data

    def test_register_returns_profile_without_secrets(self):
        response = self.api.post(reverse('accounts_api:register'), self.register_payload(), format='json')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['email'], 'api@example.test')
        for secret in ('password', 'password_confirm', 'is_superuser', 'is_staff', 'username'):
            self.assertNotIn(secret, body)
        self.assertNotIn(PASSWORD, response.content.decode())
        self.assertTrue(AuditLog.objects.filter(action='register', metadata__source='api').exists())

    def test_register_validation_errors(self):
        make_user(email='api@example.test')
        response = self.api.post(reverse('accounts_api:register'),
                                 self.register_payload(email='API@example.test'), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('email', response.json())

        response = self.api.post(reverse('accounts_api:register'),
                                 self.register_payload(email='new@example.test', password='123',
                                                       password_confirm='123'), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.json())

    def test_me_requires_authentication(self):
        self.assertIn(self.api.get(reverse('accounts_api:me')).status_code, (401, 403))
        self.assertIn(self.api.patch(reverse('accounts_api:me'), {'first_name': 'X'},
                                     format='json').status_code, (401, 403))

    def test_me_returns_only_own_profile(self):
        me = make_user()
        make_user(email='other@example.test', first_name='Other')
        self.api.force_authenticate(me)
        body = self.api.get(reverse('accounts_api:me')).json()
        self.assertEqual(body['email'], 'anna@example.test')
        self.assertNotIn('password', body)

    def test_patch_updates_own_profile_and_ignores_protected_fields(self):
        me = make_user()
        other = make_user(email='other@example.test', first_name='Other')
        self.api.force_authenticate(me)
        response = self.api.patch(reverse('accounts_api:me'), {
            'first_name': 'Anya', 'country': 'TJ', 'city': City.objects.get(name='Dushanbe').pk,
            'email': 'hijack@example.test', 'is_staff': True, 'id': other.pk,
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        me.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(me.first_name, 'Anya')
        self.assertEqual(me.email, 'anna@example.test')
        self.assertFalse(me.is_staff)
        self.assertEqual(other.first_name, 'Other')
        self.assertEqual(response.json()['city_name'], 'Dushanbe')

    def test_patch_validation(self):
        self.api.force_authenticate(make_user())
        url = reverse('accounts_api:me')
        bad_city = self.api.patch(url, {'country': 'TJ', 'city': City.objects.get(name='Berlin').pk},
                                  format='json')
        self.assertEqual(bad_city.status_code, 400)
        self.assertIn('city', bad_city.json())
        self.assertEqual(self.api.patch(url, {'timezone': 'Mars/Base'}, format='json').status_code, 400)
        self.assertEqual(self.api.patch(url, {'birth_date': '2999-01-01'}, format='json').status_code, 400)
        self.assertEqual(self.api.patch(url, {'first_name': '  '}, format='json').status_code, 400)

    def test_put_is_not_allowed(self):
        self.api.force_authenticate(make_user())
        self.assertEqual(self.api.put(reverse('accounts_api:me'), {}, format='json').status_code, 405)

    def test_avatar_upload_via_api(self):
        self.api.force_authenticate(make_user())
        response = self.api.patch(reverse('accounts_api:me'), {'avatar': png_file()}, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('/media/avatars/', response.json()['avatar'])

    def test_session_patch_without_csrf_is_rejected(self):
        make_user()
        client = APIClient(enforce_csrf_checks=True)
        client.login(email='anna@example.test', password=PASSWORD)
        response = client.patch(reverse('accounts_api:me'), {'first_name': 'X'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_logout_ends_session(self):
        user = make_user()
        self.api.login(email='anna@example.test', password=PASSWORD)
        response = self.api.post(reverse('accounts_api:logout'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.api.get(reverse('accounts_api:me')).status_code, (401, 403))
        self.assertTrue(AuditLog.objects.filter(user=user, action='logout').exists())

    def test_reference_lists_are_public(self):
        countries = self.api.get(reverse('accounts_api:countries')).json()
        self.assertTrue(any(c['code'] == 'TJ' for c in countries))
        cities = self.api.get(reverse('accounts_api:cities'), {'country': 'tj'}).json()
        self.assertTrue(cities)
        self.assertTrue(all(c['country'] == 'TJ' for c in cities))

    def test_existing_status_api_still_works(self):
        self.assertEqual(self.api.get(reverse('api:status')).json()['database'], 'ok')
