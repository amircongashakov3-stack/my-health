"""Stage 12 — Smart Notifications Center. Synthetic data only; no network;
e-mail uses Django's in-memory backend; push is a placeholder."""

import datetime
from io import StringIO
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import City
from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.doctors import services as doctors
from apps.doctors.sources import demo as demo_providers
from apps.doctors.models import Doctor
from apps.doctors.tests import make_clinic, make_doctor, slot_at
from apps.family import services as family
from apps.family.middleware import SESSION_KEY
from apps.family.tests import add_child, share
from apps.prescriptions.models import Prescription
from apps.reminders import services as reminders
from apps.reminders.models import DoseEvent, Notification as Legacy
from apps.reminders.tests import add_time, at, make_med
from apps.reports.models import LabReport

from . import channels, producers, scheduler, services
from .models import Announcement, Category, Notification, NotificationDelivery, NotificationPreference, NotificationSettings

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
EMAIL_ON = dict(NOTIFICATIONS_EMAIL_ENABLED=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')


def make_user(email, tz='UTC', city=None, **extra):
    return User.objects.create_user(email=email, password=PASSWORD, first_name=email.split('@')[0].title(),
                                    last_name='Synthetic', timezone=tz, city=city,
                                    country=city.country if city else None, **extra)


def set_prefs(user, **values):
    prefs = services.get_settings(user)
    for key, value in values.items():
        setattr(prefs, key, value)
    prefs.save()
    return prefs


def note(recipient, key='k1', category=Category.SYSTEM, **extra):
    fields = dict(category=category, kind='test', title=extra.pop('title', 'Synthetic title'),
                  preview_title='Synthetic preview', source_module='test', recipients=[recipient], dedupe_key=key)
    fields.update(extra)
    return services.publish(**fields)


class Base(TestCase):
    def setUp(self):
        self.user = make_user('owner@example.test')
        self.other = make_user('stranger@example.test')
        self.client.force_login(self.user)

    def api(self, user=None):
        client = APIClient()
        client.force_login(user or self.user)
        return client


# ====================================================================== core

class CoreTests(Base):
    def test_creation_and_deduplication(self):
        self.assertEqual(len(note(self.user)), 1)
        self.assertEqual(note(self.user), [])                                  # same event → nothing new
        self.assertEqual(Notification.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(recipient=self.user, category='system', kind='x', title='x', preview_title='x',
                                        source_module='x', dedupe_key='k1', scheduled_for=timezone.now())

    def test_publish_survives_concurrent_duplicate(self):
        with mock.patch.object(Notification.objects, 'get_or_create', side_effect=IntegrityError):
            self.assertEqual(note(self.user, 'race'), [])

    def test_read_unread_counter_mark_all_dismiss(self):
        for i in range(3):
            note(self.user, f'k{i}')
        self.assertEqual(services.unread_count(self.user), 3)
        api = self.api()
        first = Notification.objects.first()
        api.post(f'/api/v1/notification-center/{first.pk}/read/')
        self.assertEqual(api.get('/api/v1/notification-center/unread-count/').json()['unread'], 2)
        api.post(f'/api/v1/notification-center/{first.pk}/unread/')
        self.assertEqual(services.unread_count(self.user), 3)
        self.assertEqual(api.post('/api/v1/notification-center/read-all/').json()['marked'], 3)
        self.assertEqual(services.unread_count(self.user), 0)
        self.assertEqual(api.post(f'/api/v1/notification-center/{first.pk}/dismiss/').status_code, 204)
        self.assertEqual(api.get('/api/v1/notification-center/').json()['count'], 2)
        page = self.client.get(reverse('notifications:list'))
        self.assertEqual(page.context['unread_notifications'], 0)

    def test_filtering_and_pagination(self):
        for i in range(23):
            note(self.user, f's{i}')
        note(self.user, 'sec', category=Category.SECURITY)
        api = self.api()
        data = api.get('/api/v1/notification-center/').json()
        self.assertEqual((data['count'], data['pages'], len(data['results'])), (24, 2, 20))
        self.assertEqual(api.get('/api/v1/notification-center/?category=security').json()['count'], 1)
        self.assertEqual(api.get('/api/v1/notification-center/?category=nope').status_code, 400)
        self.assertEqual(api.get('/api/v1/notification-center/?page=9').status_code, 404)
        services.mark_read(Notification.objects.get(dedupe_key='sec'))
        self.assertEqual(api.get('/api/v1/notification-center/?status=read').json()['count'], 1)
        self.assertEqual(api.get('/api/v1/notification-center/?status=unread').json()['count'], 23)
        page = self.client.get(reverse('notifications:list'), {'category': 'security'})
        self.assertEqual(len(page.context['items']), 1)
        self.assertContains(self.client.get(reverse('notifications:list'), {'page': 2}), 'Page 2 of 2')

    def test_ownership_and_idor(self):
        item = note(self.user, 'mine', title='Private synthetic')[0]
        api = self.api(self.other)
        for method, url in (('get', ''), ('post', 'read/'), ('post', 'unread/'), ('post', 'dismiss/')):
            self.assertEqual(getattr(api, method)(f'/api/v1/notification-center/{item.pk}/{url}').status_code, 404)
        self.assertEqual(api.get('/api/v1/notification-center/').json()['count'], 0)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('notifications:open', args=[item.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('notifications:mark', args=[item.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('notifications:dismiss', args=[item.pk])).status_code, 404)
        item.refresh_from_db()
        self.assertIsNone(item.read_at)
        self.assertIsNone(item.dismissed_at)
        self.assertEqual(APIClient().get('/api/v1/notification-center/').status_code, 403)
        self.assertEqual(self.api().put(f'/api/v1/notification-center/{item.pk}/', {}).status_code, 405)

    def test_scheduled_and_expired_items_are_hidden(self):
        now = timezone.now()
        note(self.user, 'future', scheduled_for=now + datetime.timedelta(hours=1))
        note(self.user, 'old', scheduled_for=now - datetime.timedelta(hours=2),
             expires_at=now - datetime.timedelta(hours=1))
        self.assertEqual(services.unread_count(self.user), 0)

    @override_settings(NOTIFICATIONS_MAX_PER_HOUR=2)
    def test_rate_limit_except_security(self):
        for i in range(4):
            note(self.user, f'r{i}', category=Category.LAB)
        self.assertEqual(Notification.objects.filter(category='lab').count(), 2)
        for i in range(4):
            note(self.user, f'sec{i}', category=Category.SECURITY)
        self.assertEqual(Notification.objects.filter(category='security').count(), 4)

    def test_pages_render_and_bell_links_to_center(self):
        note(self.user, 'x')
        for name in ('list', 'settings'):
            self.assertEqual(self.client.get(reverse(f'notifications:{name}')).status_code, 200)
        page = self.client.get(reverse('core:dashboard'))
        self.assertContains(page, 'href="/app/notifications/" data-bell-toggle')
        self.assertContains(page, 'data-count-url="/api/v1/notification-center/unread-count/"')
        self.assertEqual(page.context['unread_notifications'], 1)
        self.assertContains(self.client.get(reverse('notifications:list'), {'status': 'read'}),
                            'No notifications match this filter')

    def test_announcement(self):
        item = Announcement.objects.create(title='Synthetic maintenance', message='Planned downtime (synthetic).')
        self.assertEqual(producers.announcement(item), 2)
        self.assertEqual(producers.announcement(item), 0)                      # idempotent
        self.assertIsNotNone(Announcement.objects.get().published_at)


# ====================================================================== preferences, quiet hours, timezone

class PreferenceTests(Base):
    def test_category_switches(self):
        services.set_preference(self.user, Category.LAB, in_app=False)
        self.assertEqual(note(self.user, 'lab', category=Category.LAB), [])
        services.set_preference(self.user, Category.LAB, in_app=False, email=True)
        created = note(self.user, 'lab2', category=Category.LAB)
        self.assertIsNotNone(created[0].dismissed_at)                          # e-mail only: hidden in the app
        self.assertEqual(created[0].deliveries.get().channel, 'email')

    def test_security_is_essential(self):
        with self.assertRaises(services.NotificationError):
            services.set_preference(self.user, Category.SECURITY, in_app=False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            NotificationPreference.objects.create(user=self.user, category='security', in_app=False)
        r = self.api().patch('/api/v1/notification-center/preferences/',
                             {'categories': [{'category': 'security', 'in_app': False}]}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_external_channels_off_by_default(self):
        table = services.preferences_table(self.user)
        self.assertTrue(all(not r['email'] and not r['push'] for r in table))
        self.assertFalse(NotificationDelivery.objects.exists())
        note(self.user, 'x')
        self.assertFalse(NotificationDelivery.objects.exists())

    def test_preferences_api_and_validation(self):
        api = self.api()
        data = api.get('/api/v1/notification-center/preferences/').json()
        self.assertEqual(len(data['categories']), len(Category.values))
        r = api.patch('/api/v1/notification-center/preferences/', {
            'categories': [{'category': 'medication', 'email': True}],
            'settings': {'dose_lead_minutes': 30, 'family_notifications': True}}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(NotificationPreference.objects.get(category='medication').email)
        self.assertEqual(NotificationSettings.objects.get(user=self.user).dose_lead_minutes, 30)
        bad = [{'owner': 1}, {'settings': {'dose_lead_minutes': 999}}, {'settings': {'is_staff': True}},
               {'categories': [{'category': 'medication', 'email': 'yes'}]}, {'categories': [{'category': 'x'}]},
               {'settings': {'quiet_hours_enabled': True, 'quiet_start': '22:00', 'quiet_end': '22:00'}}]
        for payload in bad:
            self.assertEqual(api.patch('/api/v1/notification-center/preferences/', payload, format='json').status_code,
                             400, payload)
        channels_data = api.get('/api/v1/notification-center/channels/').json()['channels']
        self.assertEqual({c['channel']: c['available'] for c in channels_data},
                         {'in_app': True, 'email': False, 'push': False})

    def test_settings_page(self):
        r = self.client.post(reverse('notifications:settings'), {
            'medication-in_app': 'on', 'lab-email': 'on', 'dose_lead_minutes': 10, 'appointment_lead_hours': 12,
            'quiet_hours_enabled': 'on', 'quiet_start': '22:00', 'quiet_end': '07:00', 'timezone': 'Asia/Dushanbe'})
        self.assertRedirects(r, reverse('notifications:settings'))
        prefs = NotificationSettings.objects.get(user=self.user)
        self.assertEqual((prefs.quiet_start, prefs.timezone), (datetime.time(22), 'Asia/Dushanbe'))
        self.assertFalse(NotificationPreference.objects.get(category='lab').in_app)
        self.assertTrue(NotificationPreference.objects.get(category='security').in_app)

    def test_quiet_hours_span_midnight(self):
        prefs = set_prefs(self.user, quiet_hours_enabled=True,
                                                    quiet_start=datetime.time(22), quiet_end=datetime.time(7))
        tz = ZoneInfo('Asia/Dushanbe')                                         # UTC+5
        inside = datetime.datetime(2026, 12, 1, 23, 30, tzinfo=tz)
        self.assertTrue(services.in_quiet_hours(prefs, inside, tz))
        self.assertEqual(services.after_quiet_hours(prefs, inside, tz),
                         datetime.datetime(2026, 12, 2, 2, 0, tzinfo=datetime.timezone.utc))     # 07:00 local
        outside = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=tz)
        self.assertEqual(services.after_quiet_hours(prefs, outside, tz), outside)

    def test_quiet_hours_end_in_dst_gap(self):
        prefs = set_prefs(self.user, quiet_hours_enabled=True,
                                                    quiet_start=datetime.time(22), quiet_end=datetime.time(2, 30))
        tz = ZoneInfo('Europe/Berlin')
        moment = datetime.datetime(2027, 3, 28, 0, 30, tzinfo=datetime.timezone.utc)                # 01:30 CET
        result = services.after_quiet_hours(prefs, moment, tz)
        self.assertGreater(result, moment)
        self.assertFalse(services.in_quiet_hours(prefs, result, tz))
        self.assertEqual(result, datetime.datetime(2027, 3, 28, 1, 30, tzinfo=datetime.timezone.utc))  # 03:30 CEST

    @override_settings(**EMAIL_ON)
    def test_quiet_hours_defer_email(self):
        set_prefs(self.user, quiet_hours_enabled=True, quiet_start=datetime.time(0),
                                            quiet_end=datetime.time(23, 59))
        services.set_preference(self.user, Category.SYSTEM, email=True)
        now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
        item = note(self.user, 'q', now=now, scheduled_for=now)[0]
        delivery = item.deliveries.get()
        self.assertGreater(delivery.scheduled_at, now)
        self.assertEqual(scheduler.deliver(now), {})
        self.assertEqual(len(mail.outbox), 0)


# ====================================================================== medication

class MedicationTests(Base):
    def setUp(self):
        super().setUp()
        self.med = make_med(self.user, name='Synthomycin')
        add_time(self.med, 9)

    def kinds(self):
        return sorted(Notification.objects.filter(cancelled_at__isnull=True).values_list('kind', flat=True))

    def test_upcoming_due_unrecorded_and_no_duplicates(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        self.assertIn('dose_upcoming', self.kinds())
        upcoming = Notification.objects.get(kind='dose_upcoming')
        self.assertIn('09:00', upcoming.title)
        self.assertNotIn('Synthomycin', upcoming.preview_title)
        producers.medication(self.user, at(2026, 11, 20, 8, 52))
        self.assertEqual(Notification.objects.filter(kind='dose_upcoming').count(), 1)
        producers.medication(self.user, at(2026, 11, 20, 9, 5))                # Stage 5 dose-due, mirrored
        due = Notification.objects.get(kind='dose_due')
        self.assertEqual(due.legacy_id, Legacy.objects.get(kind='dose_due').pk)
        producers.medication(self.user, at(2026, 11, 20, 11, 30))
        today = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 20))
        unrecorded = Notification.objects.get(kind='dose_unrecorded', source_id=today.pk)
        self.assertIn('do not take an extra dose', unrecorded.body)
        self.assertNotIn('double', (unrecorded.title + unrecorded.body).lower())
        for _ in range(3):
            producers.medication(self.user, at(2026, 11, 20, 11, 40))
        self.assertEqual(Notification.objects.filter(kind='dose_unrecorded', source_id=today.pk).count(), 1)
        self.assertFalse(DoseEvent.objects.exclude(status='pending').exists())   # never marked automatically

    def test_timezone(self):
        user = make_user('tz@example.test', tz='Asia/Dushanbe')
        med = make_med(user, name='Tzomycin')
        add_time(med, 9)                                                       # 09:00 local = 04:00 UTC
        producers.medication(user, at(2026, 11, 20, 3, 50))
        self.assertIn('09:00', Notification.objects.get(recipient=user, kind='dose_upcoming').title)

    def test_dst_schedule(self):
        user = make_user('dst@example.test', tz='Europe/Berlin')
        med = make_med(user, name='Dstomycin', since=at(2027, 3, 20, 0, 0))
        add_time(med, 9, since=at(2027, 3, 20, 0, 0))
        producers.medication(user, at(2027, 3, 29, 6, 50))                     # 08:50 CEST (UTC+2)
        item = Notification.objects.get(recipient=user, kind='dose_upcoming')
        self.assertIn('09:00', item.title)

    def test_obsolete_reminders_are_cancelled(self):
        set_prefs(self.user, unrecorded_dose_reminders=False)
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        dose = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 20))
        reminders.mark_taken(dose, now=at(2026, 11, 20, 8, 55))
        producers.cancel_obsolete(at(2026, 11, 20, 8, 56))
        self.assertIsNotNone(Notification.objects.get(kind='dose_upcoming').cancelled_at)
        self.assertEqual(services.unread_count(self.user, at(2026, 11, 20, 8, 56)), 0)

    def test_schedule_change_cancels_and_never_edits_schedule(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        schedule = self.med.schedules.get()
        schedule.time_of_day = datetime.time(10)
        schedule.save()
        reminders.ensure_doses(self.user, at(2026, 11, 20, 8, 51))             # moves the untouched future dose
        producers.cancel_obsolete(at(2026, 11, 20, 8, 51))
        self.assertIsNotNone(Notification.objects.get(kind='dose_upcoming').cancelled_at)
        self.assertEqual(self.med.schedules.get().time_of_day, datetime.time(10))

    def test_course_ending(self):
        self.med.end_date = datetime.date(2026, 11, 21)
        self.med.save()
        producers.medication(self.user, at(2026, 11, 20, 12, 0))
        item = Notification.objects.get(kind='course_ending')
        self.assertIn('does not extend or change schedules', item.body)

    def test_preferences_respected(self):
        set_prefs(self.user, dose_lead_minutes=0, unrecorded_dose_reminders=False)
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        producers.medication(self.user, at(2026, 11, 20, 11, 30))
        self.assertNotIn('dose_upcoming', self.kinds())
        self.assertNotIn('dose_unrecorded', self.kinds())

    def test_legacy_read_sync_both_ways(self):
        producers.medication(self.user, at(2026, 11, 20, 9, 5))
        item = Notification.objects.get(kind='dose_due')
        services.mark_read(item)
        self.assertIsNotNone(Legacy.objects.get(kind='dose_due').read_at)
        producers.medication(self.user, at(2026, 11, 21, 9, 5))
        self.client.post(reverse('reminders:notifications_read'), {'_profile': 'self'})
        self.assertEqual(Notification.objects.filter(kind='dose_due', read_at__isnull=True).count(), 0)


# ====================================================================== scheduler & delivery

@override_settings(**EMAIL_ON)
class SchedulerTests(Base):
    def setUp(self):
        super().setUp()
        self.med = make_med(self.user, name='Synthomycin')
        add_time(self.med, 9)
        services.set_preference(self.user, Category.MEDICATION, email=True)
        set_prefs(self.user, unrecorded_dose_reminders=False)     # one delivery per test (the upcoming dose)

    def test_command_is_idempotent_and_sends_private_previews(self):
        with mock.patch('django.utils.timezone.now', return_value=at(2026, 11, 20, 8, 50)):
            call_command('run_notifications', stdout=StringIO())
            call_command('run_notifications', stdout=StringIO())
        self.assertEqual(Notification.objects.filter(kind='dose_upcoming').count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertNotIn('Synthomycin', message.subject + message.body)        # private by default
        self.assertIn('not an emergency service', message.body)
        delivery = NotificationDelivery.objects.get()
        self.assertEqual((delivery.status, delivery.attempts), ('sent', 1))

    def test_details_only_when_allowed(self):
        set_prefs(self.user, show_details_in_external=True)
        scheduler.run(at(2026, 11, 20, 8, 50))
        self.assertIn('Synthomycin', mail.outbox[0].subject)

    def test_concurrent_workers_cannot_double_send(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        delivery = NotificationDelivery.objects.get()
        now = at(2026, 11, 20, 8, 51)
        copy = NotificationDelivery.objects.get(pk=delivery.pk)
        results = [scheduler.deliver_one(delivery, now), scheduler.deliver_one(copy, now)]
        self.assertEqual(sorted(results), ['sent', 'skipped'])
        self.assertEqual(len(mail.outbox), 1)

    def test_restart_recovery(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        NotificationDelivery.objects.update(status='sending', attempts=1, locked_until=at(2026, 11, 20, 8, 52))
        self.assertEqual(scheduler.deliver(at(2026, 11, 20, 8, 51)), {})       # still locked by the "crashed" worker
        stats = scheduler.deliver(at(2026, 11, 20, 9, 0))
        self.assertEqual(stats, {'sent': 1})
        self.assertEqual(NotificationDelivery.objects.get().attempts, 2)

    def test_failed_delivery_retries_then_fails(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        now = at(2026, 11, 20, 8, 51)
        with mock.patch('apps.notifications.channels.send_mail', side_effect=OSError('smtp down')), \
                mock.patch('logging.Logger._log') as logged:
            for minutes in (0, 5, 20, 60):
                scheduler.deliver(now + datetime.timedelta(minutes=minutes))
        delivery = NotificationDelivery.objects.get()
        self.assertEqual((delivery.status, delivery.attempts, delivery.error_category), ('failed', 3, 'transport'))
        self.assertNotIn('Synthomycin', str(logged.call_args_list))           # no content in logs
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(NOTIFICATIONS_EMAIL_ENABLED=False)
    def test_email_not_configured_is_never_sent(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        scheduler.deliver(at(2026, 11, 20, 8, 51))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(NotificationDelivery.objects.get().error_category, 'not_configured')

    def test_push_is_a_placeholder(self):
        services.set_preference(self.user, Category.SYSTEM, push=True)
        item = note(self.user, 'p')[0]
        delivery = item.deliveries.get(channel='push')
        self.assertEqual((delivery.status, delivery.error_category), ('skipped', 'not_configured'))
        self.assertFalse(channels.CHANNELS['push'].available())

    def test_obsolete_delivery_cancelled(self):
        producers.medication(self.user, at(2026, 11, 20, 8, 50))
        reminders.mark_taken(DoseEvent.objects.get(local_date=datetime.date(2026, 11, 20)),
                             now=at(2026, 11, 20, 8, 50))
        scheduler.run(at(2026, 11, 20, 8, 51))
        self.assertEqual(NotificationDelivery.objects.get().status, 'cancelled')
        self.assertEqual(len(mail.outbox), 0)


# ====================================================================== prescriptions & labs

class DocumentTests(Base):
    def test_prescription_notifications(self):
        rx = Prescription.objects.create(user=self.user, recognition_status='ok', title='SECRET-RX-TITLE',
                                         recognised_text='Amoxisynth 500 mg')
        item = Notification.objects.get(kind='prescription_review')
        self.assertNotIn('Amoxisynth', item.title + item.body + item.preview_title)
        self.assertNotIn('SECRET-RX-TITLE', item.title + item.body)
        self.assertEqual(services.link_url(item), reverse('prescriptions:review', args=[rx.pk]))
        rx.status = 'confirmed'
        rx.save()
        item.refresh_from_db()
        self.assertIsNotNone(item.cancelled_at)
        Prescription.objects.create(user=self.user, recognition_status='failed')
        self.assertTrue(Notification.objects.filter(kind='prescription_failed').exists())
        Prescription.objects.create(user=self.user)                            # manual entry: nothing
        self.assertEqual(Notification.objects.filter(category='prescription').count(), 2)

    def test_lab_notifications(self):
        report = LabReport.objects.create(user=self.user, recognition_status='ok', recognised_text='Glucose 9.9')
        item = Notification.objects.get(kind='lab_review')
        self.assertNotIn('9.9', item.title + item.body + item.preview_title + item.preview_body)
        self.assertIn('need your confirmation', item.title)
        LabReport.objects.filter(pk=report.pk).update(status='confirmed')
        report.refresh_from_db()
        producers.lab_report(report)
        item.refresh_from_db()
        self.assertIsNotNone(item.cancelled_at)
        LabReport.objects.create(user=self.user, recognition_status='no_text')
        self.assertTrue(Notification.objects.filter(kind='lab_failed').exists())

    def test_producer_failure_never_breaks_the_action(self):
        with mock.patch.object(producers, 'prescription', side_effect=RuntimeError('boom')):
            rx = Prescription.objects.create(user=self.user, recognition_status='ok')
        self.assertTrue(Prescription.objects.filter(pk=rx.pk).exists())


# ====================================================================== appointments & messages

class AppointmentTests(Base):
    def setUp(self):
        super().setUp()
        self.city = City.objects.select_related('country').get(name='Dushanbe')
        self.provider = make_user('provider@example.test', city=self.city)
        self.clinic = make_clinic(self.city)
        self.doctor = make_doctor(self.clinic, user=self.provider)

    def test_request_confirm_reminder_cancel(self):
        a = doctors.request_appointment(self.user, self.user, self.doctor, slot_at(self.doctor))
        mine = Notification.objects.get(recipient=self.user, kind='appointment_requested')
        self.assertIn('NOT a confirmed appointment', mine.body)
        self.assertTrue(Notification.objects.filter(recipient=self.provider, kind='provider_requested').exists())
        doctors.change_status(a, 'confirmed', self.provider, 'provider')
        self.assertTrue(Notification.objects.filter(recipient=self.user, kind='appointment_confirmed').exists())
        self.assertFalse(Notification.objects.filter(recipient=self.provider, kind='provider_confirmed').exists())
        producers.appointment_reminders(a.starts_at - datetime.timedelta(hours=2))
        reminder = Notification.objects.get(kind='appointment_reminder')
        doctors.change_status(a, 'cancelled', self.user, 'patient')
        producers.cancel_obsolete()
        reminder.refresh_from_db()
        self.assertIsNotNone(reminder.cancelled_at)
        self.assertTrue(Notification.objects.filter(recipient=self.provider, kind='provider_cancelled').exists())
        self.assertTrue(Notification.objects.filter(recipient=self.user, kind='appointment_cancelled').exists())

    def test_rejected(self):
        a = doctors.request_appointment(self.user, self.user, self.doctor, slot_at(self.doctor))
        doctors.change_status(a, 'rejected', self.provider, 'provider')
        self.assertTrue(Notification.objects.filter(kind='appointment_rejected', recipient=self.user).exists())

    def test_demo_appointments_are_labelled(self):
        demo_providers.load_city(self.city)
        d = Doctor.objects.filter(source__code='demo-providers', accepts_appointments=True).first()
        from apps.doctors import scheduling
        doctors.request_appointment(self.user, self.user, d, scheduling.day_slots(d, slot_at(d, weekday_only=True).date())[0].starts_at)
        item = Notification.objects.get(kind='appointment_requested')
        self.assertTrue(item.is_demo)
        self.assertTrue(item.title.startswith('DEMO (simulated)'))
        self.assertIn('no real medical appointment was booked', item.body)
        self.assertIn('DEMO', item.preview_title)
        self.assertContains(self.client.get(reverse('notifications:list')), 'DEMO — simulated')

    def test_doctor_messages_without_content(self):
        a = doctors.request_appointment(self.user, self.user, self.doctor, slot_at(self.doctor))
        c = doctors.start_conversation(self.user, self.user, a)
        doctors.send_message(c, self.provider, 'provider', 'SECRET-SYNTHETIC-REPLY')
        item = Notification.objects.get(kind='message_from_doctor')
        self.assertNotIn('SECRET', item.title + item.body + item.preview_title)
        self.assertEqual(services.link_url(item), reverse('appointments:conversation', args=[c.pk]))
        doctors.send_message(c, self.user, 'patient', 'SECRET-SYNTHETIC-QUESTION')
        item = Notification.objects.get(kind='message_from_patient')
        self.assertEqual(item.recipient, self.provider)
        self.assertNotIn('SECRET', item.title + item.body)


# ====================================================================== family health

class FamilyTests(Base):
    T = dict(tz='Asia/Dushanbe')

    def setUp(self):
        super().setUp()
        self.child = add_child(self.user)
        self.kid = self.child.profile_user
        self.caregiver = make_user('caregiver@example.test')
        self.viewer = make_user('viewer@example.test')
        self.cg_access = share(self.user, self.child, self.caregiver, 'caregiver')
        share(self.user, self.child, self.viewer, 'viewer')
        med = make_med(self.kid, name='Kidomycin')
        add_time(med, 9)

    def test_namespace_is_account_level(self):
        self.assertNotIn('notifications', family.MEDICAL_NAMESPACES)
        self.assertNotIn('notifications_api', family.MEDICAL_NAMESPACES)
        for ns in ('reminders', 'reminders_api', 'appointments', 'assistant'):
            self.assertIn(ns, family.MEDICAL_NAMESPACES)

    def test_owner_notified_others_only_by_choice(self):
        producers.medication(self.kid, at(2026, 11, 20, 8, 50, tz='Asia/Dushanbe'))
        recipients = set(Notification.objects.filter(kind='dose_upcoming').values_list('recipient__email', flat=True))
        self.assertEqual(recipients, {'owner@example.test'})
        set_prefs(self.caregiver, family_notifications=True, unrecorded_dose_reminders=False)
        set_prefs(self.viewer, family_notifications=True)
        producers.medication(self.kid, at(2026, 11, 20, 8, 52, tz='Asia/Dushanbe'))
        recipients = set(Notification.objects.filter(kind='dose_upcoming').values_list('recipient__email', flat=True))
        self.assertEqual(recipients, {'owner@example.test', 'caregiver@example.test'})
        item = Notification.objects.get(recipient=self.user, kind='dose_upcoming')
        self.assertIn('for Kid Synthetic', item.title)
        self.assertNotIn('Kid', item.preview_title)
        self.assertContains(self.client.get(reverse('notifications:list')), 'Kid Synthetic')

    @override_settings(**EMAIL_ON)
    def test_revocation_is_immediate(self):
        set_prefs(self.caregiver, family_notifications=True, unrecorded_dose_reminders=False)
        services.set_preference(self.caregiver, Category.MEDICATION, email=True)
        producers.medication(self.kid, at(2026, 11, 20, 8, 50, tz='Asia/Dushanbe'))
        item = Notification.objects.get(recipient=self.caregiver, kind='dose_upcoming')
        api = self.api(self.caregiver)
        self.assertEqual(api.get(f'/api/v1/notification-center/{item.pk}/').status_code, 200)
        # Access ends before delivery: nothing is sent and the item is gone.
        family.revoke_access(self.user, self.cg_access)
        self.assertEqual(api.get(f'/api/v1/notification-center/{item.pk}/').status_code, 404)
        self.assertFalse(Notification.objects.filter(recipient=self.caregiver, profile=self.kid).exists())
        scheduler.deliver(at(2026, 11, 20, 8, 51, tz='Asia/Dushanbe'))
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(Notification.objects.filter(recipient=self.caregiver, kind='family_access_ended').exists())
        producers.medication(self.kid, at(2026, 11, 20, 8, 53, tz='Asia/Dushanbe'))
        self.assertFalse(Notification.objects.filter(recipient=self.caregiver, profile=self.kid).exists())

    @override_settings(**EMAIL_ON)
    def test_delivery_rechecks_access(self):
        set_prefs(self.caregiver, family_notifications=True, unrecorded_dose_reminders=False)
        services.set_preference(self.caregiver, Category.MEDICATION, email=True)
        producers.medication(self.kid, at(2026, 11, 20, 8, 50, tz='Asia/Dushanbe'))
        from apps.family.models import FamilyAccess
        FamilyAccess.objects.filter(pk=self.cg_access.pk).update(status='revoked', revoked_at=timezone.now())
        scheduler.deliver(at(2026, 11, 20, 8, 51, tz='Asia/Dushanbe'))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(NotificationDelivery.objects.get().error_category, 'access')
        self.assertFalse(services.visible_qs(self.caregiver).filter(profile=self.kid).exists())

    def test_open_switches_profile_only_after_confirmation(self):
        producers.medication(self.kid, at(2026, 11, 20, 8, 50, tz='Asia/Dushanbe'))
        item = Notification.objects.get(recipient=self.user, kind='dose_upcoming')
        page = self.client.get(reverse('notifications:open', args=[item.pk]))
        self.assertContains(page, "Open Kid Synthetic's profile?")
        self.assertIsNone(self.client.session.get(SESSION_KEY))
        r = self.client.post(reverse('notifications:open', args=[item.pk]))
        self.assertRedirects(r, reverse('reminders:today'), fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], self.child.pk)
        own = note(self.user, 'own', category=Category.MEDICATION, profile=self.user, link='reminders_today')[0]
        self.assertContains(self.client.get(reverse('notifications:open', args=[own.pk])), 'Open your own profile?')
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse('notifications:open', args=[item.pk])).status_code, 404)

    def test_no_cross_profile_publication(self):
        self.assertEqual(note(self.other, 'x', profile=self.kid), [])          # no access → never created
        self.assertFalse(Notification.objects.filter(recipient=self.other).exists())

    def test_access_granted_notification(self):
        self.assertTrue(Notification.objects.filter(recipient=self.caregiver, kind='family_access_granted').exists())
        self.assertFalse(Notification.objects.filter(recipient=self.user, kind='family_access_granted').exists())


# ====================================================================== security

class SecurityTests(Base):
    def test_security_notifications(self):
        log_action(AuditLog.Action.PASSWORD_CHANGE, user=self.user)
        item = Notification.objects.get(kind='password_change')
        self.assertEqual((item.category, item.priority), ('security', 'high'))
        for _ in range(3):
            log_action(AuditLog.Action.LOGIN_FAILED, user=self.user)
        self.assertEqual(Notification.objects.filter(kind='login_failed').count(), 1)

    def test_unsafe_links(self):
        with self.assertRaises(services.NotificationError):
            note(self.user, 'evil', link='https://evil.example')
        item = note(self.user, 'ok', link='prescription', link_args=[1])[0]
        for args in (['1'], [True], [-1], [1, 2], 'x'):
            item.link_args = args
            self.assertEqual(services.link_url(item), reverse('notifications:list'), args)
        item.link = 'javascript:alert(1)'
        self.assertEqual(services.link_url(item), reverse('notifications:list'))
        item.save()
        page = self.client.get(reverse('notifications:list')).content.decode()
        self.assertNotIn('javascript:alert', page)
        self.assertNotIn('evil.example', page)

    def test_xss(self):
        note(self.user, 'x', title='<script>alert(1)</script>', body='<img src=x onerror=alert(2)>')
        page = self.client.get(reverse('notifications:list')).content.decode()
        self.assertNotIn('<script>alert(1)</script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)
        self.assertNotIn('<img src=x onerror', page)
        data = self.api().get('/api/v1/notification-center/').json()
        self.assertEqual(data['results'][0]['title'], '<script>alert(1)</script>')   # JSON: data, rendered via textContent

    def test_csrf(self):
        item = note(self.user, 'x')[0]
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse('notifications:mark', args=[item.pk])).status_code, 403)
        self.assertEqual(client.post(reverse('notifications:read_all')).status_code, 403)
        api = APIClient(enforce_csrf_checks=True)
        api.login(email='owner@example.test', password=PASSWORD)
        self.assertEqual(api.post(f'/api/v1/notification-center/{item.pk}/read/').status_code, 403)
        item.refresh_from_db()
        self.assertIsNone(item.read_at)

    def test_safe_redirect_after_mark(self):
        item = note(self.user, 'x')[0]
        r = self.client.post(reverse('notifications:mark', args=[item.pk]), {'next': 'https://evil.example/'})
        self.assertRedirects(r, reverse('notifications:list'))

    def test_migrations_consistent(self):
        out = StringIO()
        call_command('makemigrations', '--check', '--dry-run', stdout=out, stderr=out)
        self.assertIn('No changes detected', out.getvalue())
