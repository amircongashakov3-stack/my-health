"""Stage 15 — administration dashboard. Synthetic data only; run with outbound network blocked."""

import datetime
from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import City, Country
from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.doctors.models import Appointment, Clinic, Doctor, ProviderApplication, Review, Specialty
from apps.health.models import Measurement
from apps.notifications.models import Announcement, Notification, NotificationDelivery
from apps.pharmacies.models import DataSource, Pharmacy

from . import rbac, services
from .models import DirectoryReport, FeatureFlag, SupportTicket, TicketMessage

User = get_user_model()
PASSWORD = 'Synthetic-Admin-Pass-2026!'

PAGES = {  # url -> capability
    '/management/': 'view_dashboard', '/management/users/': 'view_users', '/management/roles/': 'view_users',
    '/management/providers/applications/': 'manage_providers', '/management/providers/doctors/': 'manage_providers',
    '/management/providers/clinics/': 'manage_providers', '/management/moderation/': 'moderate_content',
    '/management/pharmacies/': 'manage_directory', '/management/catalog/': 'manage_catalog',
    '/management/geography/': 'manage_geography', '/management/tickets/': 'handle_tickets',
    '/management/announcements/': 'manage_announcements', '/management/announcements/new/': 'manage_announcements',
    '/management/notifications/': 'view_notifications_ops', '/management/ai/': 'view_ai_ops',
    '/management/analytics/': 'view_analytics', '/management/audit/': 'view_audit',
    '/management/audit/export.csv': 'export_audit', '/management/system/': 'view_config',
    '/management/translations/': 'view_translations', '/management/search/?q=te': 'view_dashboard',
}
APIS = {
    '/api/v1/management/overview/': 'view_dashboard', '/api/v1/management/users/': 'view_users',
    '/api/v1/management/roles/': 'view_users', '/api/v1/management/provider-applications/': 'manage_providers',
    '/api/v1/management/doctors/': 'manage_providers', '/api/v1/management/clinics/': 'manage_providers',
    '/api/v1/management/pharmacies/': 'manage_directory', '/api/v1/management/geography/cities/': 'manage_geography',
    '/api/v1/management/tickets/': 'handle_tickets', '/api/v1/management/reviews/': 'moderate_content',
    '/api/v1/management/notifications/': 'view_notifications_ops', '/api/v1/management/announcements/': 'manage_announcements',
    '/api/v1/management/ai/': 'view_ai_ops', '/api/v1/management/audit/': 'view_audit',
    '/api/v1/management/system/': 'view_config', '/api/v1/management/feature-flags/': 'view_config',
}


def make_user(email, **extra):
    city = extra.pop('city', None)
    return User.objects.create_user(email=email, password=PASSWORD, first_name=email.split('@')[0].title(),
                                    last_name='Synthetic', city=city, country=city.country if city else None, **extra)


def with_role(user, *roles):
    rbac.sync_groups()
    for role in roles:
        user.groups.add(Group.objects.get(name=rbac.group_name(role)))
    return user


def client_for(user):
    """Stage 16: privileged accounts complete real two-step verification first."""
    c = Client()
    c.force_login(user)
    if user.is_superuser or user.is_staff or rbac.is_admin(user):
        from apps.accounts.testing import mfa_ready
        mfa_ready(c, user)
    return c


class Base(TestCase):
    def setUp(self):
        rbac.sync_groups()
        self.city = City.objects.select_related('country').get(name='Dushanbe')
        self.su = make_user('root@example.test', is_superuser=True, is_staff=True)
        self.admin = with_role(make_user('admin@example.test'), 'administrator')
        self.patient = make_user('patient@example.test', city=self.city)
        self.other = make_user('other@example.test', city=self.city)
        self.manual = DataSource.objects.get(code='manual-providers')
        self.demo_source = DataSource.objects.filter(kind='demo').first() or DataSource.objects.create(
            code='demo-t15', name='DEMO t15', kind='demo')

    def make_doctor(self, name='Dr. Real', source=None, user=None):
        clinic = Clinic.objects.create(source=source or self.manual, external_id=f'c-{name}', name=f'Clinic {name}',
                                       kind='private_clinic', country=self.city.country, city=self.city,
                                       data_updated_at=timezone.now())
        doctor = Doctor.objects.create(source=source or self.manual, external_id=f'd-{name}', full_name=name,
                                       data_updated_at=timezone.now(), user=user)
        doctor.clinics.add(clinic)
        doctor.specialties.add(Specialty.objects.get(code='cardiologist'))
        return doctor


class AccessTests(Base):
    def test_anonymous_redirected_and_api_denied(self):
        c = Client()
        r = c.get('/management/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/accounts/login/', r['Location'])
        self.assertEqual(c.get('/api/v1/management/overview/').status_code, 403)

    def test_ordinary_user_and_provider_denied_everywhere(self):
        provider = make_user('prov@example.test')
        self.make_doctor('Dr. Provider', user=provider)
        for user in (self.patient, provider):
            c = client_for(user)
            for url in PAGES:
                self.assertEqual(c.get(url).status_code, 403, url)
            for url in APIS:
                self.assertEqual(c.get(url).status_code, 403, url)
        self.assertTrue(AuditLog.objects.filter(user=self.patient, action='admin_denied').exists())

    def test_permission_matrix_per_role(self):
        for role, (_, caps) in rbac.ROLES.items():
            if role == rbac.SUPER_ADMIN:
                continue
            user = with_role(make_user(f'{role}@example.test'), role)
            c = client_for(user)
            for url, cap in PAGES.items():
                expected = 200 if cap in caps else 403
                self.assertEqual(c.get(url).status_code, expected, f'{role} {url}')
            for url, cap in APIS.items():
                expected = 200 if cap in caps else 403
                self.assertEqual(c.get(url).status_code, expected, f'{role} {url}')

    def test_superuser_sees_everything(self):
        c = client_for(self.su)
        for url in list(PAGES) + list(APIS):
            self.assertEqual(c.get(url).status_code, 200, url)

    def test_family_profile_or_inactive_never_admin(self):
        fam = with_role(make_user('fam@example.test', is_family_profile=True), 'administrator')
        self.assertFalse(rbac.is_admin(fam))
        self.admin.is_active = False
        self.assertFalse(rbac.has_cap(self.admin, 'view_dashboard'))
        self.assertFalse(rbac.has_cap(self.su, 'not_a_capability'))

    def test_revocation_takes_effect_on_next_request(self):
        c = client_for(self.admin)
        self.assertEqual(c.get('/management/users/').status_code, 200)
        self.admin.groups.clear()
        self.assertEqual(c.get('/management/users/').status_code, 403)

    def test_admin_role_does_not_open_medical_records(self):
        m = Measurement.objects.create(user=self.patient, kind='weight', value=Decimal('77.7'), measured_at=timezone.now())
        c = client_for(self.su)
        self.assertEqual(c.get(f'/api/v1/health/measurements/{m.pk}/').status_code, 404)
        for url in PAGES:
            if 'export' in url:
                continue
            self.assertNotContains(c.get(url), '77.7', msg_prefix=url)
        page = c.get(f'/management/users/{self.patient.pk}/')
        self.assertNotContains(page, '77.7')
        self.assertNotContains(page, 'pbkdf2')


class RoleTests(Base):
    def test_administrator_cannot_grant_admin_or_superuser(self):
        target = make_user('t@example.test')
        for role in ('administrator', rbac.SUPER_ADMIN):
            with self.assertRaises(services.PermissionDenied):
                services.set_roles(self.admin, target, [role], 'Synthetic reason', PASSWORD)
        services.set_roles(self.admin, target, ['analyst'], 'Synthetic reason', PASSWORD)
        self.assertEqual(rbac.roles_of(target), ['analyst'])
        self.assertTrue(AuditLog.objects.filter(action='role_change', metadata__target=target.pk).exists())

    def test_super_admin_grants_super_admin_and_password_required(self):
        target = make_user('t2@example.test')
        with self.assertRaises(services.ValidationError):
            services.set_roles(self.su, target, [rbac.SUPER_ADMIN], 'Synthetic reason', 'wrong')
        services.set_roles(self.su, target, [rbac.SUPER_ADMIN], 'Synthetic reason', PASSWORD)
        target.refresh_from_db()
        self.assertTrue(target.is_superuser and target.is_staff)

    def test_no_self_change_no_escalation_without_manage_roles(self):
        with self.assertRaises(services.AdminError):
            services.set_roles(self.admin, self.admin, ['analyst'], 'Synthetic reason', PASSWORD)
        support = with_role(make_user('s@example.test'), 'support_manager')
        with self.assertRaises(services.PermissionDenied):
            services.set_roles(support, self.other, ['analyst'], 'Synthetic reason', PASSWORD)
        with self.assertRaises(services.PermissionDenied):
            services.set_roles(self.admin, self.su, [], 'Synthetic reason', PASSWORD)

    def test_provider_cannot_hold_admin_role(self):
        provider = make_user('prov2@example.test')
        self.make_doctor('Dr. P2', user=provider)
        with self.assertRaises(services.AdminError):
            services.set_roles(self.su, provider, ['analyst'], 'Synthetic reason', PASSWORD)

    def test_last_superuser_protected(self):
        su2 = make_user('root2@example.test', is_superuser=True, is_staff=True)
        services.suspend(self.su, su2, 'Synthetic reason', PASSWORD)          # two active -> allowed
        services.reactivate(self.su, su2, 'Synthetic reason', PASSWORD)
        # Simulate a concurrent change: the actor's account was deactivated in the database, so
        # su2 is now the LAST active superuser and must stay a Super Admin and active.
        User.objects.filter(pk=self.su.pk).update(is_active=False)
        su2.refresh_from_db()
        with self.assertRaises(services.AdminError):
            services.suspend(self.su, su2, 'Synthetic reason', PASSWORD)
        with self.assertRaises(services.AdminError):
            services.set_roles(self.su, su2, [], 'Synthetic reason', PASSWORD)
        with self.assertRaises(services.AdminError):
            services.set_roles(su2, su2, [], 'Synthetic reason', PASSWORD)        # never on oneself

    def test_role_page_view_post(self):
        target = make_user('t3@example.test')
        c = client_for(self.admin)
        r = c.post(f'/management/users/{target.pk}/action/', {'action': 'roles', 'roles': ['support_manager'],
                                                              'reason': 'Synthetic reason', 'password': PASSWORD})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(rbac.roles_of(target), ['support_manager'])
        # mass assignment: extra fields are ignored
        c.post(f'/management/users/{target.pk}/action/', {'action': 'roles', 'roles': [], 'is_superuser': '1',
                                                          'reason': 'Synthetic reason', 'password': PASSWORD})
        target.refresh_from_db()
        self.assertFalse(target.is_superuser)
        self.assertEqual(rbac.roles_of(target), [])


class SuspensionTests(Base):
    def test_suspension_ends_existing_sessions_and_keeps_records(self):
        Measurement.objects.create(user=self.patient, kind='weight', value=Decimal('70'), measured_at=timezone.now())
        pc = Client()
        pc.login(email='patient@example.test', password=PASSWORD)
        self.assertEqual(pc.get('/app/').status_code, 200)
        c = client_for(self.admin)
        r = c.post(f'/management/users/{self.patient.pk}/action/', {'action': 'suspend', 'reason': 'Synthetic abuse',
                                                                    'password': PASSWORD})
        self.assertEqual(r.status_code, 302)
        self.patient.refresh_from_db()
        self.assertFalse(self.patient.is_active)
        self.assertEqual(pc.get('/app/').status_code, 302)                   # old session no longer works
        self.assertEqual(Measurement.objects.filter(user=self.patient).count(), 1)
        self.assertFalse(Client().login(email='patient@example.test', password=PASSWORD))
        services.reactivate(self.admin, self.patient, 'Synthetic reason', PASSWORD)
        self.assertTrue(Client().login(email='patient@example.test', password=PASSWORD))
        self.assertEqual(AuditLog.objects.filter(action='account_status', metadata__target=self.patient.pk).count(), 2)

    def test_reason_and_password_required(self):
        with self.assertRaises(services.ValidationError):
            services.suspend(self.admin, self.patient, '', PASSWORD)
        with self.assertRaises(services.ValidationError):
            services.suspend(self.admin, self.patient, 'Synthetic reason', 'wrong-password')
        self.assertTrue(AuditLog.objects.filter(user=self.admin, action='admin_denied', metadata__reason='reauth').exists())

    def test_session_revocation(self):
        pc = Client()
        pc.login(email='patient@example.test', password=PASSWORD)
        removed = services.revoke_user_sessions(self.admin, self.patient, 'Synthetic reason')
        self.assertGreaterEqual(removed, 1)
        self.assertEqual(pc.get('/app/').status_code, 302)

    def test_admin_cannot_change_superuser_or_family_profile(self):
        with self.assertRaises(services.PermissionDenied):
            services.suspend(self.admin, self.su, 'Synthetic reason', PASSWORD)
        fam = make_user('child@example.test', is_family_profile=True)
        with self.assertRaises(services.AdminError):
            services.suspend(self.admin, fam, 'Synthetic reason', PASSWORD)
        self.assertEqual(client_for(self.admin).get(f'/management/users/{fam.pk}/').status_code, 404)

    def test_rate_limit(self):
        for _ in range(services.ADMIN_ACTIONS_PER_MINUTE):
            log_action(AuditLog.Action.ROLE_CHANGE, user=self.admin)
        with self.assertRaises(services.AdminError):
            services.revoke_user_sessions(self.admin, self.patient, 'Synthetic reason')


class ProviderTests(Base):
    def test_application_workflow_and_suspension(self):
        applicant = make_user('applicant@example.test')
        app = ProviderApplication.objects.create(user=applicant, full_name='Dr. Applicant', licence_reference='LIC-1')
        mod = with_role(make_user('mod@example.test'), 'medical_moderator')
        with self.assertRaises(services.ValidationError):
            services.decide_application(mod, app, 'approve', '')
        services.decide_application(mod, app, 'under_review', 'Checking registry')
        app.refresh_from_db()
        self.assertEqual(app.status, 'under_review')
        services.decide_application(mod, app, 'approve', 'Registry entry matches')
        app.refresh_from_db()
        self.assertEqual((app.status, app.reviewed_by, app.decision_reason), ('approved', mod, 'Registry entry matches'))
        from apps.doctors.services import provider_doctor
        doctor = provider_doctor(applicant)
        self.assertIsNotNone(doctor)
        self.assertEqual(doctor.verification_status, 'unverified')               # access != verification
        services.decide_application(mod, app, 'suspend', 'Complaint under investigation')
        self.assertIsNone(provider_doctor(applicant))
        services.decide_application(mod, ProviderApplication.objects.get(pk=app.pk), 'reinstate', 'Resolved fine')
        self.assertIsNotNone(provider_doctor(applicant))
        with self.assertRaises(services.AdminError):
            services.decide_application(mod, ProviderApplication.objects.get(pk=app.pk), 'approve', 'Again now')

    def test_demo_never_verified_and_real_verification_recorded(self):
        mod = with_role(make_user('mod2@example.test'), 'medical_moderator')
        demo = self.make_doctor('Dr. Demo', source=self.demo_source)
        r = client_for(mod).post(f'/management/providers/doctors/{demo.pk}/', {
            'action': 'verify', 'method': 'registry', 'reference': 'REG-1', 'reason': 'Synthetic check'})
        self.assertEqual(r.status_code, 302)
        demo.refresh_from_db()
        self.assertEqual(demo.verification_status, 'unverified')
        real = self.make_doctor('Dr. Real2')
        services.set_verification(mod, real, True, 'registry', 'REG-2', 'Registry checked')
        real.refresh_from_db()
        self.assertEqual(real.verification_status, 'verified')
        from apps.platform_admin import stats
        self.assertEqual(stats.overview()['doctors'][2], 1)                    # DEMO never counted as verified

    def test_visibility_and_report_handling(self):
        doctor = self.make_doctor('Dr. Vis')
        mod = with_role(make_user('mod3@example.test'), 'medical_moderator')
        services.set_visibility(mod, doctor, False, 'Duplicate entry', 'manage_providers')
        doctor.refresh_from_db()
        self.assertFalse(doctor.is_active)
        self.assertTrue(Doctor.objects.filter(pk=doctor.pk).exists())          # hidden, not deleted
        pc = client_for(self.patient)
        pc.post('/app/support/report-directory/', {'target_type': 'doctor', 'target_id': doctor.pk,
                                                   'reason': 'Wrong phone number', 'next': 'https://evil.example/'})
        report = DirectoryReport.objects.get()
        services.handle_report(mod, report, 'fixed', 'Phone corrected')
        report.refresh_from_db()
        self.assertEqual((report.status, report.handled_by), ('fixed', mod))
        content = with_role(make_user('content@example.test'), 'content_manager')
        with self.assertRaises(services.PermissionDenied):
            services.handle_report(content, report, 'dismissed', 'Not mine')


class ModerationTests(Base):
    def test_moderation_keeps_review_text(self):
        doctor = self.make_doctor('Dr. Rev')
        now = timezone.now()
        a = Appointment.objects.create(patient=self.patient, doctor=doctor, starts_at=now - datetime.timedelta(days=2),
                                       ends_at=now - datetime.timedelta(days=2, minutes=-30), status='completed')
        review = Review.objects.create(appointment=a, doctor=doctor, patient=self.patient, rating=4,
                                       comment='<b>Synthetic</b> comment', status='hidden')
        mod = with_role(make_user('mod4@example.test'), 'medical_moderator')
        page = client_for(mod).get('/management/moderation/')
        self.assertContains(page, '&lt;b&gt;Synthetic&lt;/b&gt; comment')
        self.assertNotContains(page, self.patient.email)
        services.moderate_review(mod, review, 'publish', 'Reviewed, acceptable')
        review.refresh_from_db()
        self.assertEqual((review.status, review.comment, review.rating), ('published', '<b>Synthetic</b> comment', 4))
        self.assertTrue(AuditLog.objects.filter(action='moderation', metadata__review=review.pk).exists())
        with self.assertRaises(services.PermissionDenied):
            services.moderate_review(self.patient, review, 'reject', 'Not allowed')


class TicketTests(Base):
    def test_ticket_flow_internal_notes_and_isolation(self):
        pc = client_for(self.patient)
        r = pc.post('/app/support/', {'category': 'technical', 'subject': '<script>alert(1)</script>',
                                      'message': 'Synthetic problem'})
        ticket = SupportTicket.objects.get()
        self.assertRedirects(r, f'/app/support/{ticket.reference}/', fetch_redirect_response=False)
        support = with_role(make_user('support@example.test'), 'support_manager')
        sc = client_for(support)
        page = sc.get(f'/management/tickets/{ticket.reference}/')
        self.assertContains(page, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotContains(page, '<script>alert(1)</script>')
        sc.post(f'/management/tickets/{ticket.reference}/', {'action': 'note', 'body': 'INTERNAL-NOTE-XYZ'})
        sc.post(f'/management/tickets/{ticket.reference}/', {'action': 'reply', 'body': 'Visible reply'})
        self.assertEqual(TicketMessage.objects.filter(is_internal=True).count(), 1)
        user_page = pc.get(f'/app/support/{ticket.reference}/')
        self.assertContains(user_page, 'Visible reply')
        self.assertNotContains(user_page, 'INTERNAL-NOTE-XYZ')
        api = pc.get(f'/api/v1/support/tickets/{ticket.reference}/').json()
        self.assertNotIn('INTERNAL-NOTE-XYZ', str(api))
        self.assertEqual(client_for(self.other).get(f'/app/support/{ticket.reference}/').status_code, 404)
        self.assertEqual(client_for(self.other).get(f'/api/v1/support/tickets/{ticket.reference}/').status_code, 404)
        with self.assertRaises(services.PermissionDenied):
            services.reply(self.patient, ticket, 'x', internal=True)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'waiting_user')
        services.update_ticket(support, ticket, status='resolved', assignee=support)
        ticket.refresh_from_db()
        self.assertEqual((ticket.status, ticket.assigned_to), ('resolved', support))
        with self.assertRaises(services.ValidationError):
            services.update_ticket(support, ticket, status='in_progress')     # not an allowed transition
        with self.assertRaises(services.ValidationError):
            services.update_ticket(support, ticket, assignee=self.other)      # only support staff

    def test_ticket_limits_and_flag(self):
        for i in range(5):
            services.create_ticket(self.patient, 'other', f'S{i}', 'M')
        with self.assertRaises(services.AdminError):
            services.create_ticket(self.patient, 'other', 'S', 'M')
        FeatureFlag.objects.create(key='support_tickets', enabled=False)
        self.assertEqual(client_for(self.other).post('/api/v1/support/tickets/', {}).status_code, 503)


class DirectoryTests(Base):
    def test_pharmacy_visibility_and_geography(self):
        content = with_role(make_user('cm@example.test'), 'content_manager')
        pharmacy = Pharmacy.objects.first()
        if pharmacy:
            services.set_visibility(content, pharmacy, False, 'Closed permanently', 'manage_directory')
            pharmacy.refresh_from_db()
            self.assertFalse(pharmacy.is_active)
        services.set_geo_active(content, self.city, False, 'Coverage paused')
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.city_id, self.city.pk)                    # user setting kept
        names = [c['name'] for c in client_for(self.other).get('/api/v1/accounts/cities/').json()]
        self.assertNotIn('Dushanbe', names)
        from backend_2.forms import FormaProfilya
        form = FormaProfilya(instance=self.patient)
        self.assertIn(self.city, form.fields['city'].queryset)                  # current choice stays valid
        self.assertNotIn(self.city, FormaProfilya(instance=self.other.__class__()).fields['city'].queryset)
        with self.assertRaises(Exception):
            services.set_city_timezone(content, self.city, 'Not/AZone', 'Wrong zone test')

    def test_catalog_change_requires_source_and_is_audited(self):
        from apps.alternatives.models import MedicineProduct
        product = MedicineProduct.objects.create(source=self.manual, external_id='t15-1', brand_name='Synthetic 500',
                                                 data_updated_at=timezone.now())
        mod = with_role(make_user('mod5@example.test'), 'medical_moderator')
        with self.assertRaises(services.ValidationError):
            services.set_product_status(mod, product, 'withdrawn', '', 'Withdrawn by registry')
        services.set_product_status(mod, product, 'withdrawn', 'Registry notice 12', 'Withdrawn by registry')
        product.refresh_from_db()
        self.assertEqual(product.status, 'withdrawn')
        self.assertTrue(AuditLog.objects.filter(action='directory_change', metadata__object=product.pk).exists())


class AnnouncementTests(Base):
    def test_localized_publication_audience_and_confirmation(self):
        ru = make_user('ru@example.test', language='ru')
        tg = make_user('tg@example.test', language='tg')
        c = client_for(self.admin)
        c.post('/management/announcements/new/', {'title': 'Maintenance', 'message': 'Planned downtime',
                                                  'title_ru': 'Обслуживание', 'message_ru': 'Плановые работы',
                                                  'audience': 'language', 'audience_language': 'ru'})
        item = Announcement.objects.get()
        self.assertEqual(item.state, 'draft')
        self.assertEqual(Notification.objects.count(), 0)
        r = c.post(f'/management/announcements/{item.pk}/', {'action': 'publish', 'password': 'wrong'})
        self.assertEqual(Notification.objects.count(), 0)
        c.post(f'/management/announcements/{item.pk}/', {'action': 'publish', 'password': PASSWORD})
        self.assertEqual(list(Notification.objects.values_list('recipient', 'title')), [(ru.pk, 'Обслуживание')])
        self.assertFalse(Notification.objects.filter(recipient=tg).exists())
        r = c.post(f'/management/announcements/{item.pk}/', {'title': 'Changed', 'message': 'x', 'audience': 'all'})
        item.refresh_from_db()
        self.assertEqual(item.title, 'Maintenance')                           # published -> not editable

    def test_scheduled_and_expired(self):
        from apps.notifications import producers
        now = timezone.now()
        item = Announcement.objects.create(title='Later', message='m', publish_at=now + datetime.timedelta(hours=2))
        self.assertIsNone(services.publish_announcement(self.admin, item, PASSWORD))
        self.assertEqual(producers.due_announcements(now), 0)
        self.assertGreater(producers.due_announcements(now + datetime.timedelta(hours=3)), 0)
        draft = Announcement.objects.create(title='Draft', message='m', publish_at=now - datetime.timedelta(hours=1))
        producers.due_announcements(now)
        draft.refresh_from_db()
        self.assertIsNone(draft.published_at)                                  # never confirmed -> stays draft
        old = Announcement.objects.create(title='Old', message='m', expires_at=now - datetime.timedelta(minutes=1))
        with self.assertRaises(services.AdminError):
            services.publish_announcement(self.admin, old, PASSWORD)


class NotificationOpsTests(Base):
    def test_retry_only_transport_failures(self):
        n = Notification.objects.create(recipient=self.patient, category='system', kind='t', title='Secret title',
                                        preview_title='p', source_module='core', dedupe_key='k',
                                        scheduled_for=timezone.now())
        ok = NotificationDelivery.objects.create(notification=n, channel='email', status='failed',
                                                 error_category='transport', scheduled_at=timezone.now(), attempts=3)
        no = NotificationDelivery.objects.create(notification=n, channel='push', status='failed',
                                                 error_category='not_configured', scheduled_at=timezone.now())
        analyst = with_role(make_user('an@example.test'), 'analyst')
        page = client_for(analyst).get('/management/notifications/')
        self.assertNotContains(page, 'Secret title')
        with self.assertRaises(services.PermissionDenied):
            services.retry_failed_deliveries(analyst, 'Synthetic retry')
        self.assertEqual(services.retry_failed_deliveries(self.admin, 'Synthetic retry'), 1)
        ok.refresh_from_db()
        no.refresh_from_db()
        self.assertEqual((ok.status, no.status), ('pending', 'failed'))


@override_settings(AI_API_KEY='sk-synthetic-SECRET-KEY-123', AI_PROVIDER='anthropic')
class SecretsTests(Base):
    def test_no_secrets_prompts_or_conversations(self):
        from apps.ai_assistant.models import AIConversation, AIMessage
        conv = AIConversation.objects.create(owner=self.patient, profile=self.patient, title='Private chat')
        AIMessage.objects.create(conversation=conv, role='user', content='MY-PRIVATE-QUESTION')
        c = client_for(self.su)
        for url in ('/management/ai/', '/management/system/', '/api/v1/management/system/', '/api/v1/management/ai/'):
            body = c.get(url).content.decode()
            self.assertNotIn('sk-synthetic-SECRET-KEY-123', body, url)
            self.assertNotIn('MY-PRIVATE-QUESTION', body, url)
            self.assertNotIn('MH-ASSISTANT-RULES', body, url)


class AuditTests(Base):
    def test_audit_filters_safe_metadata_and_export(self):
        log_action(AuditLog.Action.MEASUREMENT_CREATE, user=self.patient, value='120/80')
        log_action(AuditLog.Action.ROLE_CHANGE, user=self.admin, reason='=HYPERLINK("http://evil")', secret='x')
        auditor = with_role(make_user('aud@example.test'), 'security_auditor')
        c = client_for(auditor)
        page = c.get('/management/audit/')
        self.assertNotContains(page, '120/80')
        self.assertNotContains(page, 'secret')
        csv_body = c.get('/management/audit/export.csv').content.decode()
        self.assertNotIn('120/80', csv_body)
        self.assertNotIn(',=HYPERLINK', csv_body)
        self.assertIn("'", csv_body)
        self.assertTrue(AuditLog.objects.filter(action='admin_export', user=auditor).exists())
        analyst = with_role(make_user('an2@example.test'), 'analyst')
        self.assertEqual(client_for(analyst).get('/management/audit/export.csv').status_code, 403)
        # the application offers no way to change or delete audit events
        self.assertEqual(c.post('/management/audit/', {'delete': '1'}).status_code, 200)
        self.assertEqual(c.delete('/api/v1/management/audit/').status_code, 405)


class FeatureFlagTests(Base):
    def test_flags_enforced_on_web_and_api(self):
        c = client_for(self.admin)
        r = c.post('/management/system/', {'key': 'ai_assistant', 'enabled': '0', 'reason': 'Maintenance window',
                                           'password': PASSWORD})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(services.flag_enabled('ai_assistant'))
        pc = client_for(self.patient)
        self.assertEqual(pc.get('/app/assistant/').status_code, 503)
        self.assertEqual(pc.get('/api/v1/assistant/conversations/').status_code, 503)
        self.assertEqual(pc.get('/app/').status_code, 200)                       # core never disabled
        with self.assertRaises(services.ValidationError):
            services.set_flag(self.admin, 'authentication', False, 'Not allowed flag', PASSWORD)
        analyst = with_role(make_user('an3@example.test'), 'analyst')
        with self.assertRaises(services.PermissionDenied):
            services.set_flag(analyst, 'ai_assistant', True, 'Not allowed role', PASSWORD)


class ApiSecurityTests(Base):
    def test_put_csrf_and_idor(self):
        c = client_for(self.admin)
        self.assertEqual(c.put('/api/v1/management/users/', {}).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        from apps.accounts.testing import mfa_ready
        helper = Client()
        helper.cookies = csrf.cookies
        mfa_ready(helper, self.admin)                 # real verification on the same session
        csrf.cookies = helper.cookies
        self.assertEqual(csrf.post(f'/management/users/{self.patient.pk}/action/', {'action': 'suspend'}).status_code,
                         403)
        self.assertEqual(csrf.post(f'/api/v1/management/users/{self.patient.pk}/suspend/', {}).status_code, 403)
        data = c.get(f'/api/v1/management/users/{self.patient.pk}/').json()
        self.assertNotIn('password', data)
        self.assertEqual(set(data), {'id', 'email', 'first_name', 'last_name', 'is_active', 'country', 'city',
                                     'language', 'date_joined', 'last_login', 'roles'})
        r = c.post(f'/api/v1/management/users/{self.patient.pk}/suspend/',
                   {'reason': 'Synthetic API test', 'password': PASSWORD}, content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.patient.refresh_from_db()
        self.assertFalse(self.patient.is_active)
        self.assertEqual(c.get('/api/v1/management/users/999999/').status_code, 404)


class DjangoAdminTests(Base):
    def test_django_admin_is_superuser_only_and_private(self):
        staff = make_user('staff@example.test', is_staff=True)
        self.assertNotEqual(client_for(staff).get('/admin/').status_code, 200)
        self.assertEqual(client_for(self.admin).get('/admin/').status_code, 302)
        c = client_for(self.su)
        self.assertEqual(c.get('/admin/').status_code, 200)
        for url in ('/admin/doctors/appointment/', '/admin/family/familymember/', '/admin/family/familyaccess/',
                    '/admin/family/familyinvitation/'):
            self.assertEqual(c.get(url).status_code, 404, url)
        page = c.get(f'/admin/accounts/user/{self.patient.pk}/change/')
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'pbkdf2')
        fam = make_user('kid@example.test', is_family_profile=True)
        self.assertNotEqual(c.get(f'/admin/accounts/user/{fam.pk}/change/').status_code, 200)
        self.assertEqual(c.post(f'/admin/accounts/user/{self.patient.pk}/delete/', {'post': 'yes'}).status_code, 403)


class MiscTests(Base):
    def test_init_command_idempotent_and_adds_nobody(self):
        out = StringIO()
        call_command('init_admin_roles', stdout=out)
        call_command('init_admin_roles', stdout=out)
        self.assertEqual(Group.objects.filter(name__startswith=rbac.GROUP_PREFIX).count(), len(rbac.ROLES) - 1)
        self.assertEqual(User.objects.filter(groups__name=rbac.group_name('analyst')).count(), 0)

    def test_pagination_and_query_efficiency(self):
        for i in range(30):
            with_role(make_user(f'bulk{i}@example.test', city=self.city), 'analyst')
        c = client_for(self.su)
        self.assertContains(c.get('/management/users/?page=2'), 'bulk')
        with CaptureQueriesContext(connection) as ctx:
            c.get('/management/users/')
        self.assertLess(len(ctx.captured_queries), 25)
        self.assertEqual(c.get('/api/v1/management/users/?page=2').json()['count'], User.objects.filter(
            is_family_profile=False).count())

    def test_small_groups_suppressed(self):
        from . import stats
        self.assertEqual(stats.suppress(3), '<5')
        self.assertEqual(stats.suppress(0), 0)
        self.assertEqual(stats.suppress(7), 7)
        page = client_for(self.su).get('/management/analytics/')
        self.assertContains(page, '&lt;5')

    def test_localization(self):
        for lang, word in (('ru', 'Обзор платформы'), ('tg', 'Шарҳи умумии платформа')):
            User.objects.filter(pk=self.su.pk).update(language=lang)
            self.assertContains(client_for(User.objects.get(pk=self.su.pk)).get('/management/'), word)

    def test_migrations_consistent(self):
        out = StringIO()
        call_command('makemigrations', '--check', '--dry-run', stdout=out)
        self.assertIn('No changes', out.getvalue())


class FamilyConsentTests(Base):
    def test_admin_roles_do_not_bypass_family_consent(self):
        from apps.family import services as family
        from apps.family.models import FamilyAccess
        from apps.family.tests import child_data
        member = family.create_member(self.patient, child_data(allergies='CHILD-ALLERGY-SECRET'))
        for actor in (self.su, self.admin):
            c = client_for(actor)
            r = c.post('/app/family/switch/', {'profile': member.pk, 'next': '/app/my-health/profile/'})
            page = c.get('/app/my-health/profile/')
            self.assertNotContains(page, 'CHILD-ALLERGY-SECRET')
            for url in PAGES:
                if 'export' not in url:
                    self.assertNotContains(c.get(url), 'CHILD-ALLERGY-SECRET', msg_prefix=url)
        self.assertFalse(FamilyAccess.objects.filter(member=member, grantee__in=[self.su, self.admin]).exists())
        # family-profile accounts are never listed or manageable in administration
        self.assertNotContains(client_for(self.su).get('/management/users/?q=Kid'), member.full_name)
