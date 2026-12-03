"""Stage 9 — Family Health. Synthetic data only; no network; no emails."""

import atexit
import datetime
import io
import json
import logging
import shutil
import tempfile
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.core.models import AuditLog
from apps.health.models import HealthProfile, Measurement
from apps.medicines.models import Medication
from apps.prescriptions.models import Prescription, PrescriptionDocument
from apps.prescriptions.tests import png_bytes
from apps.reminders import services as reminder_services
from apps.reminders.models import DoseEvent
from apps.reminders.tests import add_time

from . import services
from .middleware import SESSION_KEY
from .models import FamilyAccess, FamilyInvitation, FamilyMember, hash_token

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
TMP = tempfile.mkdtemp(prefix='myhealth-family-')
atexit.register(shutil.rmtree, TMP, True)


def make_user(email='anna@example.test', **extra):
    return User.objects.create_user(email=email, password=PASSWORD, first_name=email.split('@')[0].title(),
                                    last_name='Tester', timezone='Asia/Dushanbe', **extra)


def child_data(**extra):
    data = {'full_name': 'Kid Synthetic', 'date_of_birth': datetime.date(2018, 5, 1), 'relationship': 'son',
            'authority_basis': 'parent_guardian', 'authority_confirmed': True, 'timezone': 'Asia/Dushanbe',
            'sex': 'male', 'blood_type': 'A+', 'allergies': 'Synthetic allergy', 'chronic_conditions': ''}
    data.update(extra)
    return data


def add_child(owner, **extra):
    return services.create_member(owner, child_data(**extra))


def local_input(dt):
    return timezone.localtime(dt).strftime('%Y-%m-%dT%H:%M')


def share(owner, member, recipient, role):
    _, token = services.invite_to_share(owner, member, recipient.email, role)
    services.accept_invitation(recipient, token)
    return FamilyAccess.objects.get(member=member, grantee=recipient)


class Base(TestCase):
    def setUp(self):
        self.owner = make_user('owner@example.test')
        self.other = make_user('stranger@example.test')
        self.child = add_child(self.owner)
        self.client.force_login(self.owner)

    def switch(self, member, client=None):
        client = client or self.client
        return client.post(reverse('family:switch'), {'profile': member.pk if member else 'self', 'next': '/app/my-health/'})

    def post_measurement(self, member, client=None, value='12.5'):
        client = client or self.client
        return client.post(reverse('health:measurement_add'), {
            'kind': 'weight', 'value': value, 'measured_at': local_input(timezone.now() - datetime.timedelta(hours=1)),
            'comment': '', '_profile': member.pk if member else 'self'})


# ======================================================================
# Members: creation, validation, archival
# ======================================================================

class MemberTests(Base):
    def test_child_profile_is_isolated_account_that_cannot_sign_in(self):
        profile = self.child.profile_user
        self.assertTrue(profile.is_family_profile)
        self.assertFalse(profile.has_usable_password())
        self.assertTrue(profile.email.endswith('@' + services.PROFILE_EMAIL_DOMAIN))
        self.assertFalse(self.client_class().login(email=profile.email, password=''))
        form = PasswordResetForm({'email': profile.email})
        self.assertTrue(form.is_valid())
        self.assertEqual(list(form.get_users(profile.email)), [])          # never gets a reset email
        self.assertEqual(FamilyAccess.objects.get(member=self.child).role, 'owner')
        health = HealthProfile.objects.get(user=profile)
        self.assertEqual((health.sex, health.blood_type, health.allergies), ('male', 'A+', 'Synthetic allergy'))
        self.assertEqual(self.child.age, services.timezone.localdate().year - 2018 -
                         ((timezone.localdate().month, timezone.localdate().day) < (5, 1)))

    def test_web_creation_and_validation(self):
        url = reverse('family:add')
        base = {'full_name': 'Daughter Synthetic', 'date_of_birth': '2016-03-02', 'relationship': 'daughter',
                'timezone': 'Asia/Dushanbe', 'authority_basis': 'parent_guardian', 'height_cm': '120.5',
                'weight_kg': '22'}
        r = self.client.post(url, base)                                    # authority not confirmed
        self.assertFalse(FamilyMember.objects.filter(full_name='Daughter Synthetic').exists())
        self.assertContains(r, 'This field is required')
        future = (timezone.localdate() + datetime.timedelta(days=2)).isoformat()
        r = self.client.post(url, {**base, 'authority_confirmed': 'on', 'date_of_birth': future})
        self.assertContains(r, 'cannot be in the future')
        r = self.client.post(url, {**base, 'authority_confirmed': 'on', 'authority_basis': 'adult_consent'})
        self.assertContains(r, 'For a child')
        r = self.client.post(url, {**base, 'authority_confirmed': 'on', 'date_of_birth': '1950-01-01'})
        self.assertContains(r, 'This person is an adult')
        r = self.client.post(url, {**base, 'authority_confirmed': 'on', 'relationship': 'pet'})
        self.assertContains(r, 'Select a valid choice')
        r = self.client.post(url, {**base, 'authority_confirmed': 'on'})
        member = FamilyMember.objects.get(full_name='Daughter Synthetic')
        self.assertRedirects(r, reverse('family:member', args=[member.pk]))
        kinds = dict(Measurement.objects.filter(user=member.profile_user).values_list('kind', 'value'))
        self.assertEqual(kinds, {'height': Decimal('120.50'), 'weight': Decimal('22.00')})
        self.assertFalse(Measurement.objects.filter(user=self.owner).exists())

    def test_relationship_alone_grants_nothing(self):
        self.client.force_login(self.other)
        for name in ('family:member', 'family:edit', 'family:access', 'family:archive', 'family:photo'):
            self.assertEqual(self.client.get(reverse(name, args=[self.child.pk])).status_code, 404, name)
        self.assertEqual(self.switch(self.child).status_code, 404)

    def test_edit_and_archive(self):
        r = self.client.post(reverse('family:edit', args=[self.child.pk]), {
            'full_name': 'Kid Renamed', 'date_of_birth': '2018-05-01', 'relationship': 'son', 'timezone': 'Europe/Berlin',
            'sex': 'male', 'blood_type': 'B+', 'allergies': '', 'chronic_conditions': 'Synthetic condition'})
        self.assertRedirects(r, reverse('family:member', args=[self.child.pk]))
        self.child.refresh_from_db()
        self.assertEqual(self.child.full_name, 'Kid Renamed')
        self.assertEqual(self.child.profile_user.timezone, 'Europe/Berlin')
        self.assertEqual(HealthProfile.objects.get(user=self.child.profile_user).blood_type, 'B+')
        self.assertContains(self.client.get(reverse('family:archive', args=[self.child.pk])), 'Archive Kid Renamed?')
        self.switch(self.child)
        self.client.post(reverse('family:archive', args=[self.child.pk]))
        self.child.refresh_from_db()
        self.assertTrue(self.child.is_archived)
        self.assertIsNone(self.client.session.get(SESSION_KEY))
        self.assertEqual(self.client.get(reverse('family:member', args=[self.child.pk])).status_code, 404)
        self.assertEqual(self.switch(self.child).status_code, 404)
        self.assertTrue(User.objects.filter(pk=self.child.profile_user_id).exists())   # nothing deleted
        self.client.post(reverse('family:restore', args=[self.child.pk]))
        self.child.refresh_from_db()
        self.assertFalse(self.child.is_archived)

    @override_settings(PRIVATE_MEDIA_ROOT=TMP)
    def test_photo_is_private_and_reencoded(self):
        image = Image.new('RGB', (900, 900), 'white')
        exif = image.getexif()
        exif[0x010F] = 'SyntheticCamera'
        buffer = io.BytesIO()
        image.save(buffer, 'JPEG', exif=exif)
        services.set_photo(self.owner, self.child, SimpleUploadedFile('p.jpg', buffer.getvalue(), content_type='image/jpeg'))
        self.child.refresh_from_db()
        response = self.client.get(reverse('family:photo', args=[self.child.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        data = b''.join(response.streaming_content)
        self.assertNotIn(b'SyntheticCamera', data)
        with self.assertRaises(ValueError):
            self.child.photo.url                                            # no public URL exists
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('family:photo', args=[self.child.pk])).status_code, 404)

    def test_existing_personal_profile_unchanged(self):
        plain = make_user('plain@example.test')
        self.client.force_login(plain)
        self.post_measurement(None)
        self.assertEqual(Measurement.objects.get().user, plain)
        for url in ('/app/', '/app/my-health/', '/app/medicines/', '/app/reminders/', '/app/family/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertNotContains(self.client.get('/app/my-health/'), 'You are in the medical profile of')


# ======================================================================
# Profile switching and isolation
# ======================================================================

class IsolationTests(Base):
    def test_records_go_to_the_open_profile_only(self):
        self.switch(self.child)
        page = self.client.get('/app/my-health/')
        self.assertContains(page, 'You are in the medical profile of')
        self.assertContains(page, 'Kid Synthetic')
        self.post_measurement(self.child)
        self.assertEqual(Measurement.objects.get().user, self.child.profile_user)
        self.switch(None)
        self.assertNotContains(self.client.get(reverse('health:measurements')), '12.5')
        self.assertEqual(Measurement.objects.filter(user=self.owner).count(), 0)

    def test_forged_session_or_ids_never_open_someone_elses_profile(self):
        self.client.force_login(self.other)
        session = self.client.session
        session[SESSION_KEY] = self.child.pk
        session.save()
        r = self.client.get('/app/my-health/')
        self.assertRedirects(r, reverse('family:dashboard'))
        self.assertIsNone(self.client.session.get(SESSION_KEY))
        session = self.client.session
        session[SESSION_KEY] = self.child.pk
        session.save()
        r = self.post_measurement(self.child)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Measurement.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.FAMILY_DENIED).exists())

    def test_direct_object_urls_stay_isolated(self):
        self.switch(self.child)
        self.post_measurement(self.child)
        m = Measurement.objects.get()
        self.switch(None)                       # own profile: the child's record is not reachable by id
        self.assertEqual(self.client.get(reverse('health:measurement_edit', args=[m.pk])).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('health:measurement_edit', args=[m.pk])).status_code, 404)

    @override_settings(PRIVATE_MEDIA_ROOT=TMP)
    def test_private_medical_files(self):
        self.switch(self.child)
        self.client.post(reverse('prescriptions:scan'), {
            'document': SimpleUploadedFile('rx.png', png_bytes(), content_type='image/png'), 'method': 'none',
            '_profile': self.child.pk})
        rx = Prescription.objects.get()
        self.assertEqual(rx.user, self.child.profile_user)
        self.assertEqual(self.client.get(reverse('prescriptions:document', args=[rx.pk])).status_code, 200)
        self.switch(None)
        self.assertEqual(self.client.get(reverse('prescriptions:document', args=[rx.pk])).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('prescriptions:document', args=[rx.pk])).status_code, 404)
        self.assertTrue(PrescriptionDocument.objects.get().file.name.startswith('prescriptions/'))

    def test_api_profile_header(self):
        api = APIClient()
        api.force_login(self.owner)
        api.post('/api/v1/health/measurements/', {'kind': 'weight', 'value': '20',
                                                  'measured_at': timezone.now().isoformat()},
                 format='json', HTTP_X_PROFILE_ID=str(self.child.pk))
        self.assertEqual(Measurement.objects.get().user, self.child.profile_user)
        own = api.get('/api/v1/health/measurements/').json()
        self.assertEqual(own['count'] if isinstance(own, dict) else len(own), 0)
        stranger = APIClient()
        stranger.force_login(self.other)
        r = stranger.get('/api/v1/health/measurements/', HTTP_X_PROFILE_ID=str(self.child.pk))
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json(), {'detail': 'No access to this profile.'})
        r = stranger.get('/api/v1/health/measurements/', HTTP_X_PROFILE_ID='abc')
        self.assertEqual(r.status_code, 404)

    def test_stale_form_cannot_write_into_another_profile(self):
        self.switch(self.child)
        r = self.client.post(reverse('health:measurement_add'), {
            'kind': 'weight', 'value': '30', 'measured_at': local_input(timezone.now()), 'comment': ''})
        self.assertEqual(r.status_code, 409)                               # no marker
        r = self.post_measurement(None)                                     # form shown for "self"
        self.assertEqual(r.status_code, 409)
        self.switch(None)
        r = self.post_measurement(self.child)                               # form shown for the child
        self.assertEqual(r.status_code, 409)
        self.assertFalse(Measurement.objects.exists())

    def test_non_medical_pages_always_use_the_account(self):
        self.switch(self.child)
        page = self.client.get(reverse('accounts:profile'))
        self.assertContains(page, 'owner@example.test')
        self.assertNotContains(page, services.PROFILE_EMAIL_DOMAIN)

    def test_family_profile_user_cannot_be_used_as_a_session(self):
        self.client.force_login(self.child.profile_user)
        self.assertEqual(self.client.get('/app/my-health/').status_code, 403)


# ======================================================================
# Roles, privilege escalation
# ======================================================================

class RoleTests(Base):
    def setUp(self):
        super().setUp()
        self.helper = make_user('helper@example.test')
        self.c = self.client_class()
        self.c.force_login(self.helper)

    def med_payload(self, member):
        return {'name': 'Testomycin', 'strength': '10 mg', 'form': 'tablet', 'unit': 'tablet',
                'instructions': 'as written', 'start_date': '2026-11-01', 'end_date': '', 'stock_quantity': '',
                'low_stock_threshold': '', 'notes': '', '_profile': member.pk}

    def test_viewer_reads_only(self):
        share(self.owner, self.child, self.helper, 'viewer')
        self.switch(self.child, self.c)
        self.assertEqual(self.c.get('/app/my-health/').status_code, 200)
        self.assertEqual(self.post_measurement(self.child, self.c).status_code, 403)
        self.assertEqual(self.c.post(reverse('medicines:add'), self.med_payload(self.child)).status_code, 403)
        self.assertFalse(Medication.objects.exists())

    def test_caregiver_manages_medicines_only(self):
        share(self.owner, self.child, self.helper, 'caregiver')
        self.switch(self.child, self.c)
        self.c.post(reverse('medicines:add'), self.med_payload(self.child))
        med = Medication.objects.get()
        self.assertEqual(med.user, self.child.profile_user)
        r = self.c.post(reverse('medicines:schedule', args=[med.pk]),
                        {'time_of_day': '08:00', 'dose_amount': '1', 'days': [str(d) for d in range(7)],
                         '_profile': self.child.pk})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(med.schedules.count(), 1)
        self.assertEqual(self.post_measurement(self.child, self.c).status_code, 403)
        self.assertEqual(self.c.post(reverse('medicines:delete', args=[med.pk]), {'_profile': self.child.pk}).status_code, 403)
        self.assertTrue(Medication.objects.filter(pk=med.pk).exists())
        log = AuditLog.objects.filter(user=self.child.profile_user, actor=self.helper).exists()
        self.assertTrue(log)                                                # who did it is recorded

    def test_editor_cannot_delete_owner_can(self):
        share(self.owner, self.child, self.helper, 'editor')
        self.switch(self.child, self.c)
        self.post_measurement(self.child, self.c)
        m = Measurement.objects.get()
        r = self.c.post(reverse('health:measurement_delete', args=[m.pk]), {'_profile': self.child.pk})
        self.assertEqual(r.status_code, 403)
        self.switch(self.child)
        self.client.post(reverse('health:measurement_delete', args=[m.pk]), {'_profile': self.child.pk})
        self.assertFalse(Measurement.objects.exists())

    def test_no_privilege_escalation(self):
        access = share(self.owner, self.child, self.helper, 'editor')
        with self.assertRaises(services.PermissionDenied):
            services.invite_to_share(self.helper, self.child, 'x@example.test', 'viewer')
        with self.assertRaises(services.PermissionDenied):
            services.archive_member(self.helper, self.child)
        with self.assertRaises(services.PermissionDenied):
            services.change_role(self.helper, access, 'editor')
        with self.assertRaises(Exception):
            services.change_role(self.owner, access, 'owner')
        owner_row = FamilyAccess.objects.get(member=self.child, role='owner')
        with self.assertRaises(services.PermissionDenied):
            services.revoke_access(self.helper, owner_row)
        api = APIClient()
        api.force_login(self.helper)
        r = api.patch(f'/api/v1/family/access/{access.pk}/', {'role': 'viewer'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = api.post('/api/v1/family/invitations/', {'kind': 'share_profile', 'member': self.child.pk,
                                                     'email': 'x@example.test', 'role': 'viewer'}, format='json')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(api.post(f'/api/v1/family/members/{self.child.pk}/archive/').status_code, 400)
        r = api.patch(f'/api/v1/family/access/{owner_row.pk}/', {'role': 'viewer'}, format='json')
        self.assertEqual(r.status_code, 404)                               # not even visible to an editor
        owner_api = APIClient()
        owner_api.force_login(self.owner)
        r = owner_api.patch(f'/api/v1/family/access/{access.pk}/', {'role': 'owner'}, format='json')
        self.assertEqual(r.status_code, 400)
        access.refresh_from_db()
        self.assertEqual(access.role, 'editor')

    def test_revocation_is_immediate(self):
        access = share(self.owner, self.child, self.helper, 'caregiver')
        self.switch(self.child, self.c)
        self.assertEqual(self.c.get('/app/medicines/').status_code, 200)
        services.revoke_access(self.owner, access)
        # The very next request is refused — a write first (nothing saved), then a page view.
        self.assertEqual(self.c.post(reverse('medicines:add'), self.med_payload(self.child)).status_code, 403)
        self.assertFalse(Medication.objects.exists())
        self.assertIsNone(self.c.session.get(SESSION_KEY))                  # the profile was closed
        page = self.c.get('/app/medicines/')                               # own profile now, no child data
        self.assertNotContains(page, 'You are in the medical profile of')
        self.assertNotContains(page, 'Kid Synthetic')
        api = APIClient()
        api.force_login(self.helper)
        self.assertEqual(api.get('/api/v1/medications/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)

    def test_grantee_can_leave(self):
        access = share(self.owner, self.child, self.helper, 'viewer')
        self.c.post(reverse('family:sharing'), {'access': access.pk})
        access.refresh_from_db()
        self.assertEqual(access.status, 'revoked')


# ======================================================================
# Invitations and adult consent
# ======================================================================

class InvitationTests(Base):
    def setUp(self):
        super().setUp()
        self.adult = make_user('adult@example.test')

    def test_token_is_hashed_single_use_and_bound_to_recipient(self):
        invitation, token = services.invite_to_share(self.owner, self.child, 'adult@example.test', 'viewer')
        self.assertEqual(invitation.token_hash, hash_token(token))
        self.assertFalse(FamilyInvitation.objects.filter(token_hash=token).exists())
        dumped = json.dumps(list(FamilyInvitation.objects.values()), default=str)
        self.assertNotIn(token, dumped)
        with self.assertRaises(services.FamilyError):
            services.accept_invitation(self.other, token)                 # wrong account
        with self.assertRaises(services.FamilyError):
            services.accept_invitation(self.owner, token)                 # inviter
        services.accept_invitation(self.adult, token)
        with self.assertRaises(services.FamilyError):
            services.accept_invitation(self.adult, token)                 # replay
        self.assertEqual(FamilyAccess.objects.filter(member=self.child, grantee=self.adult).count(), 1)

    def test_expired_invitation(self):
        _, token = services.invite_to_share(self.owner, self.child, 'adult@example.test', 'viewer')
        later = timezone.now() + datetime.timedelta(days=8)
        with mock.patch('django.utils.timezone.now', return_value=later):
            with self.assertRaises(services.FamilyError):
                services.accept_invitation(self.adult, token)
        self.assertEqual(FamilyInvitation.objects.get().status, 'expired')
        self.assertFalse(FamilyAccess.objects.filter(grantee=self.adult).exists())

    def test_reject_and_cancel(self):
        _, token = services.invite_to_share(self.owner, self.child, 'adult@example.test', 'viewer')
        services.reject_invitation(self.adult, token)
        self.assertFalse(FamilyAccess.objects.filter(grantee=self.adult).exists())
        invitation, token = services.invite_to_share(self.owner, self.child, 'adult@example.test', 'viewer')
        services.cancel_invitation(self.owner, invitation)
        with self.assertRaises(services.FamilyError):
            services.accept_invitation(self.adult, token)

    def test_adult_consent_web_flow_and_revocation(self):
        r = self.client.post(reverse('family:invitations'), {'email': 'adult@example.test', 'role': 'viewer',
                                                             'relationship': 'mother'})
        link = r.context['new_link']
        token = link.rstrip('/').rsplit('/', 1)[1]
        self.assertFalse(FamilyMember.objects.filter(profile_user=self.adult).exists())   # nothing before consent
        c = self.client_class()
        c.force_login(self.adult)
        page = c.get(reverse('family:invite', args=[token]))
        self.assertContains(page, 'asks for access to your health records')
        c.post(reverse('family:invite', args=[token]), {'answer': 'accept'})            # consent box not ticked
        self.assertFalse(FamilyAccess.objects.filter(grantee=self.owner, member__profile_user=self.adult).exists())
        c.post(reverse('family:invite', args=[token]), {'answer': 'accept', 'consent': 'yes'})
        access = FamilyAccess.objects.get(grantee=self.owner, member__profile_user=self.adult)
        self.assertEqual((access.role, access.consent_by), ('viewer', self.adult))
        member = access.member
        self.assertTrue(member.is_linked)
        # The owner can now read the adult's records, read only.
        Measurement.objects.create(user=self.adult, kind='weight', value=Decimal('70'), measured_at=timezone.now())
        self.switch(member)
        self.assertContains(self.client.get(reverse('health:measurements')), '70')
        self.assertEqual(self.post_measurement(member).status_code, 403)
        # The adult revokes on "Who can see my data": access ends immediately.
        c.post(reverse('family:sharing'), {'access': access.pk})
        self.assertRedirects(self.client.get(reverse('health:measurements')), reverse('family:dashboard'))
        # The inviter cannot edit the adult's details or re-grant themselves.
        with self.assertRaises(services.PermissionDenied):
            services.change_role(self.owner, access, 'editor')

    def test_api_invitation_requires_explicit_consent(self):
        api = APIClient()
        api.force_login(self.owner)
        r = api.post('/api/v1/family/invitations/', {'kind': 'request_access', 'email': 'adult@example.test',
                                                     'role': 'caregiver', 'relationship': 'father'}, format='json')
        self.assertEqual(r.status_code, 201)
        token = r.json()['token']
        listed = api.get('/api/v1/family/invitations/').json()
        self.assertNotIn(token, json.dumps(listed))                        # token shown only once
        adult = APIClient()
        adult.force_login(self.adult)
        self.assertEqual(adult.post('/api/v1/family/invitations/accept/', {'token': token}, format='json').status_code, 400)
        self.assertEqual(adult.post('/api/v1/family/invitations/accept/', {'token': token, 'consent': True},
                                    format='json').status_code, 200)
        self.assertEqual(adult.post('/api/v1/family/invitations/accept/', {'token': token, 'consent': True},
                                    format='json').status_code, 400)       # replay
        self.assertEqual(len(mail.outbox), 0)                              # no emails sent

    def test_invalid_invitation_inputs(self):
        with self.assertRaises(Exception):
            services.invite_to_share(self.owner, self.child, 'not-an-email', 'viewer')
        with self.assertRaises(Exception):
            services.invite_to_share(self.owner, self.child, 'adult@example.test', 'owner')
        with self.assertRaises(Exception):
            services.invite_to_share(self.owner, self.child, f'x@{services.PROFILE_EMAIL_DOMAIN}', 'viewer')
        self.client.force_login(self.adult)
        self.assertEqual(self.client.get(reverse('family:invite', args=['bogus-token'])).status_code, 404)


# ======================================================================
# Family medication management
# ======================================================================

class MedicationTests(Base):
    def setUp(self):
        super().setUp()
        self.helper = make_user('helper@example.test')
        share(self.owner, self.child, self.helper, 'caregiver')
        profile = self.child.profile_user
        self.med = Medication.objects.create(user=profile, name='Testomycin', strength='10 mg', unit='tablet',
                                             start_date=datetime.date(2026, 1, 1),
                                             doses_from=timezone.now() - datetime.timedelta(days=2))
        now = timezone.localtime(timezone.now(), timezone.get_fixed_timezone(300))
        add_time(self.med, now.hour, now.minute, since=timezone.now() - datetime.timedelta(days=2))
        reminder_services.ensure_doses(profile)
        self.dose = DoseEvent.objects.filter(user=profile, scheduled_for__lte=timezone.now() + datetime.timedelta(minutes=5)).order_by('-scheduled_for').first()

    def test_caregiver_records_intake_with_actor_and_no_duplicates(self):
        self.assertTrue(all(d.status == 'pending' for d in DoseEvent.objects.all()))   # nothing auto-taken
        c = self.client_class()
        c.force_login(self.helper)
        self.switch(self.child, c)
        url = reverse('reminders:dose_action', args=[self.dose.pk, 'taken'])
        c.post(url, {'_profile': self.child.pk})
        c.post(url, {'_profile': self.child.pk})
        self.dose.refresh_from_db()
        self.assertEqual((self.dose.status, self.dose.recorded_by), ('taken', self.helper))
        self.assertEqual(DoseEvent.objects.filter(medication=self.med, local_date=self.dose.local_date).count(), 1)
        history = c.get(reverse('reminders:history'))
        self.assertContains(history, 'by Helper Tester')
        c.post(reverse('reminders:dose_action', args=[self.dose.pk, 'undo']), {'_profile': self.child.pk})
        self.dose.refresh_from_db()
        self.assertEqual((self.dose.status, self.dose.recorded_by), ('pending', None))

    def test_reminders_are_isolated(self):
        self.switch(None)
        self.assertNotContains(self.client.get(reverse('reminders:today')), 'Testomycin')
        api = APIClient()
        api.force_login(self.other)
        self.assertEqual(api.post(f'/api/v1/reminders/{self.dose.pk}/taken/').status_code, 404)
        self.assertEqual(api.post(f'/api/v1/reminders/{self.dose.pk}/taken/',
                                  HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)
        self.dose.refresh_from_db()
        self.assertEqual(self.dose.status, 'pending')

    def test_api_dose_by_caregiver(self):
        api = APIClient()
        api.force_login(self.helper)
        r = api.post(f'/api/v1/reminders/{self.dose.pk}/taken/', HTTP_X_PROFILE_ID=str(self.child.pk))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['dose']['recorded_by'], {'self': False, 'name': 'Helper Tester'})

    def test_family_dashboard_and_overview(self):
        page = self.client.get(reverse('family:dashboard'))
        self.assertContains(page, 'Kid Synthetic')
        self.assertContains(page, 'Testomycin')
        text = page.content.decode().lower()
        self.assertIn('no health scores or risk ratings', text)          # the only mention: a disclaimer
        text = text.replace('no health scores or risk ratings', '')
        for word in ('risk score', 'health score', 'risk level', 'high risk', 'low risk'):
            self.assertNotIn(word, text)
        api = APIClient()
        api.force_login(self.helper)
        data = api.get(f'/api/v1/family/members/{self.child.pk}/overview/').json()
        self.assertEqual(data['member']['role'], 'caregiver')
        self.assertTrue(data['summary']['upcoming'] or data['summary']['intake'])
        stranger = APIClient()
        stranger.force_login(self.other)
        self.assertEqual(stranger.get(f'/api/v1/family/members/{self.child.pk}/overview/').status_code, 404)
        self.assertNotContains(self.client_class().get(reverse('family:dashboard')), 'Kid', status_code=302)


# ======================================================================
# API, CSRF, audit, deletion, migrations
# ======================================================================

class ApiTests(Base):
    def test_member_crud(self):
        api = APIClient()
        api.force_login(self.owner)
        data = api.get('/api/v1/family/members/').json()['results']
        self.assertEqual([m['full_name'] for m in data], ['Kid Synthetic'])
        self.assertFalse(data[0]['authority_verified'])
        r = api.post('/api/v1/family/members/', {'full_name': 'Api Kid', 'date_of_birth': '2019-01-01',
                                                 'relationship': 'daughter', 'authority_basis': 'parent_guardian'},
                     format='json')
        self.assertEqual(r.status_code, 400)                               # no authority confirmation
        r = api.post('/api/v1/family/members/', {'full_name': 'Api Kid', 'date_of_birth': '2019-01-01',
                                                 'relationship': 'daughter', 'authority_basis': 'parent_guardian',
                                                 'authority_confirmed': True}, format='json')
        self.assertEqual(r.status_code, 201)
        pk = r.json()['id']
        r = api.patch(f'/api/v1/family/members/{pk}/', {'full_name': 'Api Kid Two'}, format='json')
        self.assertEqual(r.json()['full_name'], 'Api Kid Two')
        self.assertEqual(api.put(f'/api/v1/family/members/{pk}/', {}, format='json').status_code, 405)
        self.assertEqual(api.post(f'/api/v1/family/members/{pk}/archive/').status_code, 200)
        self.assertEqual(api.get(f'/api/v1/family/members/{pk}/').status_code, 404)
        stranger = APIClient()
        stranger.force_login(self.other)
        self.assertEqual(stranger.get(f'/api/v1/family/members/{self.child.pk}/').status_code, 404)
        self.assertEqual(stranger.patch(f'/api/v1/family/members/{self.child.pk}/', {'full_name': 'X'},
                                        format='json').status_code, 404)
        self.assertEqual(stranger.post(f'/api/v1/family/members/{pk}/restore/').status_code, 404)
        self.assertIn(APIClient().get('/api/v1/family/members/').status_code, (401, 403))

    def test_csrf(self):
        client = self.client_class(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(reverse('family:switch'), {'profile': self.child.pk}).status_code, 403)
        api = APIClient(enforce_csrf_checks=True)
        api.force_login(self.owner)
        self.assertEqual(api.post('/api/v1/family/invitations/', {'kind': 'request_access'}, format='json').status_code, 403)

    def test_audit_and_logs_have_no_medical_data(self):
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(self.format(record) + repr(record.args))
        handler = Capture(level=logging.DEBUG)
        loggers = [logging.getLogger(n) for n in ('', 'django', 'apps')]
        for lg in loggers:
            lg.addHandler(handler)
        try:
            self.switch(self.child)
            self.post_measurement(self.child, value='17.5')
            self.post_measurement(None)                                     # refused (409) — logged?
            self.client.force_login(self.other)
            session = self.client.session
            session[SESSION_KEY] = self.child.pk
            session.save()
            self.client.get('/app/my-health/')
        finally:
            for lg in loggers:
                lg.removeHandler(handler)
        dumped = '\n'.join(records) + json.dumps(list(AuditLog.objects.values('metadata')), default=str)
        for secret in ('17.5', 'Synthetic allergy', 'Kid Synthetic'):
            self.assertNotIn(secret, dumped)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.FAMILY_SWITCH, user=self.owner).exists())
        created = AuditLog.objects.filter(user=self.child.profile_user, actor=self.owner)
        self.assertTrue(created.exists())

    def test_account_deletion(self):
        helper = make_user('helper@example.test')
        share(self.owner, self.child, helper, 'viewer')
        adult = make_user('adult@example.test')
        _, token = services.request_access(self.owner, adult.email, 'viewer', 'mother')
        services.accept_invitation(adult, token)
        Measurement.objects.create(user=self.child.profile_user, kind='weight', value=Decimal('20'), measured_at=timezone.now())
        profile_id = self.child.profile_user_id
        self.owner.delete()
        self.assertFalse(User.objects.filter(pk=profile_id).exists())      # dependent profile deleted
        self.assertFalse(Measurement.objects.exists())
        self.assertTrue(User.objects.filter(pk=adult.pk).exists())         # linked adult untouched
        self.assertFalse(FamilyAccess.objects.filter(grantee=helper).exists())

    def test_registration_cannot_use_profile_domain(self):
        self.client.logout()
        r = APIClient().post('/api/v1/accounts/register/', {
            'email': f'x@{services.PROFILE_EMAIL_DOMAIN}', 'password': PASSWORD, 'password_confirm': PASSWORD,
            'first_name': 'A', 'last_name': 'B'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_migrations_are_consistent(self):
        out = StringIO()
        call_command('makemigrations', '--check', '--dry-run', stdout=out)
        self.assertIn('No changes detected', out.getvalue())

    def test_pages_render(self):
        helper = make_user('helper@example.test')
        share(self.owner, self.child, helper, 'viewer')
        for url in (reverse('family:dashboard'), reverse('family:add'), reverse('family:member', args=[self.child.pk]),
                    reverse('family:edit', args=[self.child.pk]), reverse('family:access', args=[self.child.pk]),
                    reverse('family:archive', args=[self.child.pk]), reverse('family:archived'),
                    reverse('family:invitations'), reverse('family:sharing')):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class ExtraSecurityTests(Base):
    def test_names_are_escaped(self):
        evil = add_child(self.owner, full_name='<script>alert(1)</script>')
        for url in (reverse('family:dashboard'), reverse('family:member', args=[evil.pk])):
            page = self.client.get(url).content.decode()
            self.assertNotIn('<script>alert(1)</script>', page)
            self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)

    def test_archive_blocks_everyone_it_was_shared_with(self):
        helper = make_user('helper@example.test')
        share(self.owner, self.child, helper, 'editor')
        c = self.client_class()
        c.force_login(helper)
        self.switch(self.child, c)
        self.assertEqual(c.get('/app/my-health/').status_code, 200)
        services.archive_member(self.owner, self.child)
        self.assertRedirects(c.get('/app/my-health/'), reverse('family:dashboard'))
        api = APIClient()
        api.force_login(helper)
        self.assertEqual(api.get('/api/v1/health/measurements/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)
        self.assertEqual(api.get(f'/api/v1/family/members/{self.child.pk}/').status_code, 404)

    def test_archiving_cancels_open_invitations(self):
        _, token = services.invite_to_share(self.owner, self.child, 'late@example.test', 'viewer')
        services.archive_member(self.owner, self.child)
        late = make_user('late@example.test')
        with self.assertRaises(services.FamilyError):
            services.accept_invitation(late, token)
        self.assertFalse(FamilyAccess.objects.filter(grantee=late).exists())
