"""Stage 5 — Medicine Reminder. Synthetic data only."""

import datetime
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.medicines import services as med_services
from apps.medicines.models import InventoryAdjustment, Medication
from apps.prescriptions import services as rx_services
from apps.prescriptions.models import PrescriptionItem

from . import services
from .models import EVERY_DAY, DoseEvent, Notification, Schedule

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
UTC = datetime.timezone.utc


def at(*args, tz='UTC'):
    """Aware datetime, e.g. at(2026, 11, 28, 9, 0, tz='Asia/Dushanbe')."""
    return datetime.datetime(*args, tzinfo=ZoneInfo(tz))


class frozen:
    """Freeze django.utils.timezone.now for services, views and auto_now fields."""

    def __init__(self, moment):
        self.moment = moment

    def __enter__(self):
        self.patch = mock.patch('django.utils.timezone.now', return_value=self.moment)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


def make_user(email='anna@example.test', tz='Asia/Dushanbe'):
    return User.objects.create_user(email=email, password=PASSWORD, first_name='Anna',
                                    last_name='Tester', timezone=tz)


def make_med(user, name='Testomycin', stock=None, threshold=None, since=None, **extra):
    since = since or at(2026, 11, 1, 0, 0)
    extra.setdefault('start_date', since.date())
    med = Medication.objects.create(user=user, name=name, strength='10 mg', unit='tablet',
                                    doses_from=since, low_stock_threshold=threshold, **extra)
    if stock is not None:
        med_services.set_stock(med, Decimal(stock), reason=InventoryAdjustment.Reason.INITIAL, log=False)
        med.refresh_from_db()
    return med


def add_time(med, hh, mm=0, amount='1', weekdays=EVERY_DAY, since=None):
    return Schedule.objects.create(medication=med, time_of_day=datetime.time(hh, mm),
                                   dose_amount=Decimal(amount), weekdays=weekdays,
                                   created_at=since or at(2026, 11, 1, 0, 0))


# ======================================================================
# Schedule generation and time zones
# ======================================================================

class ScheduleTimezoneTests(TestCase):
    def setUp(self):
        self.user = make_user(tz='Asia/Dushanbe')   # UTC+5
        self.med = make_med(self.user)

    def test_local_time_is_stored_in_utc_with_correct_local_date(self):
        add_time(self.med, 8)
        add_time(self.med, 23, 30)
        services.ensure_doses(self.user, now=at(2026, 11, 28, 6, 0))  # 11:00 local
        today = DoseEvent.objects.filter(user=self.user, local_date=datetime.date(2026, 11, 28))
        times = sorted(d.scheduled_for for d in today)
        self.assertEqual(times, [at(2026, 11, 28, 3, 0), at(2026, 11, 28, 18, 30)])

    def test_late_evening_dose_near_utc_midnight_belongs_to_local_day(self):
        user = make_user('late@example.test', tz='Pacific/Auckland')  # UTC+13 in Nov
        med = make_med(user)
        add_time(med, 0, 30)  # 00:30 local = 11:30 UTC the previous day
        services.ensure_doses(user, now=at(2026, 11, 28, 0, 0))
        dose = DoseEvent.objects.get(user=user, local_date=datetime.date(2026, 11, 29))
        self.assertEqual(dose.scheduled_for, at(2026, 11, 28, 11, 30))

    def test_dst_gap_and_overlap_give_exactly_one_dose(self):
        user = make_user('ny@example.test', tz='America/New_York')
        med = make_med(user, since=at(2026, 3, 1, 0, 0))
        add_time(med, 2, 30, since=at(2026, 3, 1, 0, 0))
        services.ensure_doses(user, now=at(2026, 3, 8, 20, 0))
        gap_day = DoseEvent.objects.filter(user=user, local_date=datetime.date(2026, 3, 8))
        self.assertEqual(gap_day.count(), 1)
        # 02:30 does not exist that night: the dose moves to 03:30 EDT (07:30 UTC).
        self.assertEqual(gap_day.get().scheduled_for, at(2026, 3, 8, 7, 30))

        med2 = make_med(user, name='Second', since=at(2026, 10, 25, 0, 0))
        add_time(med2, 1, 30, since=at(2026, 10, 25, 0, 0))
        services.ensure_doses(user, now=at(2026, 11, 1, 18, 0))
        overlap = DoseEvent.objects.filter(medication=med2, local_date=datetime.date(2026, 11, 1))
        self.assertEqual(overlap.count(), 1)  # 01:30 happens twice; one dose, first occurrence
        self.assertEqual(overlap.get().scheduled_for, at(2026, 11, 1, 5, 30))

    def test_timezone_change_moves_untouched_future_doses_only(self):
        add_time(self.med, 8)
        add_time(self.med, 20)
        now = at(2026, 11, 28, 6, 0)  # 11:00 in Dushanbe
        services.ensure_doses(self.user, now=now)
        morning = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 28), scheduled_for=at(2026, 11, 28, 3, 0))
        services.mark_taken(morning, now=now)
        self.user.timezone = 'Europe/Berlin'  # UTC+1
        self.user.save()
        services.ensure_doses(self.user, now=now)
        morning.refresh_from_db()
        self.assertEqual(morning.scheduled_for, at(2026, 11, 28, 3, 0))  # recorded: unchanged
        evening = DoseEvent.objects.filter(user=self.user, schedule__time_of_day=datetime.time(20, 0),
                                           scheduled_for__gt=now).order_by('scheduled_for').first()
        self.assertEqual(evening.scheduled_for.astimezone(ZoneInfo('Europe/Berlin')).hour, 20)

    def test_weekdays_end_date_and_creation_time_are_respected(self):
        med = make_med(self.user, name='Weekly', end_date=datetime.date(2026, 11, 29),
                       since=at(2026, 11, 23, 0, 0))
        add_time(med, 9, weekdays=0b0000001, since=at(2026, 11, 23, 0, 0))  # Mondays only
        late = make_med(self.user, name='Late', since=at(2026, 11, 28, 6, 0))
        add_time(late, 8, since=at(2026, 11, 28, 6, 0))  # added at 11:00 local, 08:00 already passed
        services.ensure_doses(self.user, now=at(2026, 11, 28, 6, 0))
        self.assertEqual([d.local_date.weekday() for d in DoseEvent.objects.filter(medication=med)], [0])
        self.assertFalse(DoseEvent.objects.filter(medication=late, local_date=datetime.date(2026, 11, 28)).exists())
        self.assertTrue(DoseEvent.objects.filter(medication=late, local_date=datetime.date(2026, 11, 29)).exists())

    def test_backfill_is_limited(self):
        med = make_med(self.user, name='Old', since=at(2026, 6, 1, 0, 0), start_date=datetime.date(2026, 6, 1))
        add_time(med, 9, since=at(2026, 6, 1, 0, 0))
        services.ensure_doses(self.user, now=at(2026, 11, 28, 6, 0))
        first = DoseEvent.objects.filter(medication=med).order_by('local_date').first()
        self.assertEqual(first.local_date, datetime.date(2026, 11, 28) - datetime.timedelta(days=services.BACKFILL_DAYS))


class IdempotencyTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.med = make_med(self.user)
        add_time(self.med, 8)
        add_time(self.med, 20)

    def test_repeated_generation_and_page_loads_never_duplicate(self):
        now = at(2026, 11, 28, 6, 0)
        with frozen(now):
            services.ensure_doses(self.user)
            count = DoseEvent.objects.count()
            self.client.force_login(self.user)
            for _ in range(3):
                self.assertEqual(self.client.get(reverse('reminders:today')).status_code, 200)
            services.ensure_doses(self.user)
        self.assertEqual(DoseEvent.objects.count(), count)

    def test_database_rejects_a_duplicate_dose(self):
        services.ensure_doses(self.user, now=at(2026, 11, 28, 6, 0))
        dose = DoseEvent.objects.first()
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            DoseEvent.objects.create(user=self.user, medication=self.med, schedule=dose.schedule,
                                     local_date=dose.local_date, scheduled_for=dose.scheduled_for,
                                     dose_amount=dose.dose_amount)


# ======================================================================
# Taken / Skipped / Snooze / Undo and stock
# ======================================================================

class DoseActionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.med = make_med(self.user, stock='3', threshold='1')
        add_time(self.med, 8, amount='1')
        self.now = at(2026, 11, 28, 3, 10)  # 08:10 local
        services.ensure_doses(self.user, now=self.now)
        self.dose = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 28))

    def stock(self):
        self.med.refresh_from_db()
        return self.med.stock_quantity

    def test_taken_deducts_once_even_if_repeated(self):
        changed, shortfall = services.mark_taken(self.dose, now=self.now)
        self.assertTrue(changed)
        self.assertEqual(self.stock(), Decimal('2'))
        changed, _ = services.mark_taken(self.dose, now=self.now)
        self.assertFalse(changed)
        self.assertEqual(self.stock(), Decimal('2'))
        self.assertEqual(self.dose.adjustments.count(), 1)

    def test_stock_never_negative_and_shortfall_reported(self):
        med_services.set_stock(self.med, Decimal('0.5'))
        _, shortfall = services.mark_taken(self.dose, now=self.now)
        self.assertEqual(self.stock(), Decimal('0'))
        self.assertEqual(shortfall, Decimal('0.5'))
        with self.assertRaises(med_services.StockError):
            med_services.set_stock(self.med, Decimal('-1'))

    def test_skip_does_not_deduct_and_cannot_become_taken_silently(self):
        self.assertTrue(services.mark_skipped(self.dose, now=self.now))
        self.assertEqual(self.stock(), Decimal('3'))
        with self.assertRaises(services.DoseActionError):
            services.mark_taken(self.dose, now=self.now)
        self.dose.refresh_from_db()
        self.assertEqual(self.dose.status, 'skipped')

    def test_unrecorded_past_dose_stays_not_recorded(self):
        later = self.now + datetime.timedelta(hours=10)
        services.ensure_doses(self.user, now=later)
        self.dose.refresh_from_db()
        self.assertEqual(self.dose.status, 'pending')
        self.assertEqual(self.dose.state(later), 'not_recorded')
        self.assertEqual(self.stock(), Decimal('3'))

    def test_undo_restores_exactly_what_was_deducted(self):
        services.mark_taken(self.dose, now=self.now)
        services.undo(self.dose, now=self.now)
        self.assertEqual(self.stock(), Decimal('3'))
        self.dose.refresh_from_db()
        self.assertEqual(self.dose.status, 'pending')
        services.mark_taken(self.dose, now=self.now)  # taken again after undo deducts again once
        self.assertEqual(self.stock(), Decimal('2'))

    def test_snooze_rules(self):
        services.snooze(self.dose, 15, now=self.now)
        self.assertEqual(self.dose.snoozed_until, self.now + datetime.timedelta(minutes=15))
        self.assertEqual(self.dose.state(self.now), 'upcoming')
        with self.assertRaises(services.DoseActionError):
            services.snooze(self.dose, 7, now=self.now)  # not an allowed choice
        for _ in range(services.MAX_SNOOZES - 1):
            services.snooze(self.dose, 10, now=self.dose.snoozed_until)
        with self.assertRaises(services.DoseActionError):
            services.snooze(self.dose, 10, now=self.dose.snoozed_until)

    def test_cannot_take_far_future_dose(self):
        services.ensure_doses(self.user, now=self.now)
        tomorrow = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 29))
        with self.assertRaises(services.DoseActionError):
            services.mark_taken(tomorrow, now=self.now - datetime.timedelta(hours=10))

    def test_web_actions_and_refresh_safety(self):
        self.client.force_login(self.user)
        url = reverse('reminders:dose_action', args=[self.dose.pk, 'taken'])
        with frozen(self.now):
            response = self.client.post(url, {'next': '/app/reminders/'})
            self.assertRedirects(response, '/app/reminders/', fetch_redirect_response=False)
            self.client.post(url)  # resubmitted
            self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.stock(), Decimal('2'))
        response = self.client.post(url, {'next': 'https://evil.example/'})
        self.assertEqual(response['Location'], '/app/reminders/')

    def test_low_stock_notifies_once_per_crossing(self):
        services.mark_taken(self.dose, now=self.now)          # 3 → 2 (threshold 1)
        self.assertFalse(Notification.objects.filter(kind='low_stock').exists())
        services.undo(self.dose, now=self.now)
        med_services.set_stock(self.med, Decimal('1'))        # crosses to 1
        services._check_low_stock(self.med)
        services.collect_notifications(self.user, now=self.now)
        self.assertEqual(Notification.objects.filter(kind='low_stock').count(), 1)
        med_services.add_stock(self.med, Decimal('10'))       # back above
        med_services.set_stock(self.med, Decimal('0.5'))      # crosses again
        services._check_low_stock(self.med)
        self.assertEqual(Notification.objects.filter(kind='low_stock').count(), 2)


class CourseTests(TestCase):
    def test_course_completes_after_end_date_and_reminders_stop(self):
        user = make_user()
        med = make_med(user, end_date=datetime.date(2026, 11, 27))
        add_time(med, 8)
        services.ensure_doses(user, now=at(2026, 11, 28, 6, 0))
        med.refresh_from_db()
        self.assertEqual(med.status, 'completed')
        self.assertFalse(DoseEvent.objects.filter(medication=med, local_date__gt=datetime.date(2026, 11, 27)).exists())
        self.assertTrue(Notification.objects.filter(kind='course_completed', medication=med).exists())

    def test_pause_drops_future_doses_and_resume_does_not_backfill_pause(self):
        user = make_user()
        med = make_med(user)
        add_time(med, 8)
        now = at(2026, 11, 20, 6, 0)
        services.ensure_doses(user, now=now)
        med_services.set_status(med, Medication.Status.PAUSED, now=now)
        self.assertFalse(DoseEvent.objects.filter(medication=med, scheduled_for__gt=now).exists())
        later = at(2026, 11, 28, 6, 0)
        med_services.set_status(med, Medication.Status.ACTIVE, now=later)
        services.ensure_doses(user, now=later)
        paused_days = DoseEvent.objects.filter(medication=med, local_date__gt=datetime.date(2026, 11, 20),
                                               local_date__lt=datetime.date(2026, 11, 29))
        self.assertEqual(paused_days.count(), 0)


# ======================================================================
# Notifications
# ======================================================================

class NotificationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.med = make_med(self.user)
        add_time(self.med, 8)
        self.now = at(2026, 11, 28, 3, 5)

    def test_one_notification_per_due_dose_and_again_after_snooze(self):
        for _ in range(3):
            services.collect_notifications(self.user, now=self.now)
        self.assertEqual(Notification.objects.filter(kind='dose_due').count(), 1)
        dose = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 28))
        services.snooze(dose, 10, now=self.now)
        services.collect_notifications(self.user, now=self.now + datetime.timedelta(minutes=5))
        self.assertEqual(Notification.objects.filter(kind='dose_due').count(), 1)
        services.collect_notifications(self.user, now=self.now + datetime.timedelta(minutes=11))
        self.assertEqual(Notification.objects.filter(kind='dose_due').count(), 2)

    def test_old_backfilled_doses_do_not_spam(self):
        services.collect_notifications(self.user, now=self.now)
        # Only today's due dose notifies, not the ~27 unrecorded past days.
        self.assertEqual(Notification.objects.filter(kind='dose_due').count(), 1)

    def test_poll_and_shown_api(self):
        api = APIClient()
        api.force_authenticate(self.user)
        with frozen(self.now):
            data = api.get(reverse('reminders_api:notification-poll')).json()
            self.assertEqual(data['delivery'], 'in_app_only')
            self.assertEqual(len(data['to_show']), 1)
            nid = data['to_show'][0]['id']
            self.assertTrue(api.post(reverse('reminders_api:notification-shown', args=[nid])).json()['shown'])
            self.assertFalse(api.post(reverse('reminders_api:notification-shown', args=[nid])).json()['shown'])
            self.assertEqual(api.get(reverse('reminders_api:notification-poll')).json()['to_show'], [])

    def test_notifications_are_private(self):
        services.collect_notifications(self.user, now=self.now)
        other = make_user('other@example.test')
        api = APIClient()
        api.force_authenticate(other)
        nid = Notification.objects.get().pk
        self.assertEqual(api.get(reverse('reminders_api:notification-list')).json()['count'], 0)
        self.assertEqual(api.post(reverse('reminders_api:notification-read', args=[nid])).status_code, 404)
        self.assertEqual(api.post(reverse('reminders_api:notification-shown', args=[nid])).status_code, 404)


# ======================================================================
# Web pages, isolation, empty states, safety
# ======================================================================

class WebTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_empty_states(self):
        self.assertContains(self.client.get(reverse('medicines:list')), 'No medicines yet')
        self.assertContains(self.client.get(reverse('reminders:today')), 'No reminders yet')
        self.assertContains(self.client.get(reverse('reminders:history')), 'No doses to show yet')
        self.assertContains(self.client.get(reverse('medicines:inventory')), 'Nothing to track yet')
        self.assertContains(self.client.get(reverse('core:dashboard')), 'No active medicines')
        self.assertContains(self.client.get(reverse('reminders:notifications')), 'No notifications')

    def test_add_edit_schedule_and_delete_flow(self):
        response = self.client.post(reverse('medicines:add'), {
            'name': 'Testomycin', 'strength': '10 mg', 'form': 'tablet', 'unit': 'tablet',
            'instructions': '1 tablet twice a day', 'start_date': '2026-11-01', 'end_date': '',
            'stock_quantity': '20', 'low_stock_threshold': '5', 'notes': ''})
        med = Medication.objects.get()
        self.assertRedirects(response, reverse('medicines:schedule', args=[med.pk]))
        self.assertEqual(med.stock_quantity, Decimal('20'))
        self.assertEqual(med.adjustments.get().reason, 'initial')
        self.assertEqual(med.schedules.count(), 0)  # instructions never become times automatically

        r = self.client.post(reverse('medicines:schedule', args=[med.pk]),
                             {'time_of_day': '08:00', 'dose_amount': '1', 'days': ['0', '1', '2', '3', '4', '5', '6']})
        self.assertRedirects(r, reverse('medicines:schedule', args=[med.pk]))
        r = self.client.post(reverse('medicines:schedule', args=[med.pk]),
                             {'time_of_day': '08:00', 'dose_amount': '1', 'days': ['0']})
        self.assertIn('time_of_day', r.context['form'].errors)        # duplicate time
        r = self.client.post(reverse('medicines:schedule', args=[med.pk]),
                             {'time_of_day': '20:00', 'dose_amount': '0.5', 'days': []})
        self.assertIn('days', r.context['form'].errors)
        self.client.post(reverse('medicines:schedule', args=[med.pk]),
                         {'time_of_day': '20:00', 'dose_amount': '0.5', 'days': ['5', '6']})
        self.assertEqual(sorted(s.weekdays for s in med.schedules.all()), [0b1100000, EVERY_DAY])

        r = self.client.post(reverse('medicines:edit', args=[med.pk]), {
            'name': 'Testomycin', 'strength': '10 mg', 'form': 'tablet', 'unit': 'tablet',
            'instructions': '1 tablet twice a day', 'start_date': '2026-11-05', 'end_date': '2026-11-01',
            'low_stock_threshold': '5', 'notes': ''})
        self.assertIn('end_date', r.context['form'].errors)

        for page in ('medicines:detail', 'medicines:schedule', 'medicines:delete'):
            self.assertEqual(self.client.get(reverse(page, args=[med.pk])).status_code, 200)
        self.client.post(reverse('medicines:delete', args=[med.pk]))
        self.assertFalse(Medication.objects.exists())
        self.assertFalse(DoseEvent.objects.exists())

    def test_inventory_page_rejects_negative_and_updates(self):
        med = make_med(self.user, stock='5')
        url = reverse('medicines:inventory')
        r = self.client.post(url, {'medication': med.pk, f'm{med.pk}-action': 'set', f'm{med.pk}-quantity': '-2'})
        self.assertEqual(r.status_code, 200)
        med.refresh_from_db()
        self.assertEqual(med.stock_quantity, Decimal('5'))
        self.client.post(url, {'medication': med.pk, f'm{med.pk}-action': 'refill', f'm{med.pk}-quantity': '10'})
        med.refresh_from_db()
        self.assertEqual(med.stock_quantity, Decimal('15'))

    def test_other_users_data_is_404(self):
        other = make_user('other@example.test')
        med = make_med(other, stock='5')
        schedule = add_time(med, 8)
        services.ensure_doses(other, now=at(2026, 11, 28, 6, 0))
        dose = DoseEvent.objects.filter(user=other).first()
        for name, args in [('medicines:detail', [med.pk]), ('medicines:edit', [med.pk]),
                           ('medicines:schedule', [med.pk]), ('medicines:delete', [med.pk]),
                           ('medicines:schedule_edit', [med.pk, schedule.pk])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404, name)
        self.assertEqual(self.client.post(reverse('medicines:status', args=[med.pk]), {'status': 'paused'}).status_code, 404)
        self.assertEqual(self.client.post(reverse('reminders:dose_action', args=[dose.pk, 'taken'])).status_code, 404)
        self.assertEqual(self.client.post(reverse('medicines:inventory'), {
            'medication': med.pk, f'm{med.pk}-action': 'set', f'm{med.pk}-quantity': '0'}).status_code, 404)
        med.refresh_from_db()
        self.assertEqual((med.status, med.stock_quantity), ('active', Decimal('5')))
        dose.refresh_from_db()
        self.assertEqual(dose.status, 'pending')

    def test_skip_message_gives_no_dosing_advice(self):
        med = make_med(self.user)
        add_time(med, 8)
        now = at(2026, 11, 28, 3, 10)
        services.ensure_doses(self.user, now=now)
        dose = DoseEvent.objects.get(local_date=datetime.date(2026, 11, 28))
        with frozen(now):
            response = self.client.post(reverse('reminders:dose_action', args=[dose.pk, 'skipped']), follow=True)
            page = self.client.get(reverse('reminders:today')).content.decode().lower()
        text = ' '.join(str(m) for m in response.context['messages']).lower() + page
        for phrase in ('double', 'two doses', 'extra dose', 'take it now', 'take two', 'make up for'):
            self.assertNotIn(phrase, text)
        self.assertIn('does not give dosing advice', text)

    def test_today_page_shows_states_and_honest_notification_limits(self):
        med = make_med(self.user)
        add_time(med, 8)
        add_time(med, 20)
        with frozen(at(2026, 11, 28, 3, 10)):
            page = self.client.get(reverse('reminders:today')).content.decode()
        self.assertIn('Due now', page)
        self.assertIn('Later today', page)
        self.assertIn('They are not push notifications', page)
        self.assertNotIn('push notifications are enabled', page.lower())


class PrescriptionToMedicationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.rx = rx_services.create_manual(self.user)
        self.item = PrescriptionItem.objects.create(prescription=self.rx, medicine_name='Testomycin',
                                                    strength='10 mg', form='tablet',
                                                    instructions='1 tablet twice a day', verified=True)

    def test_draft_or_unverified_prescription_cannot_be_used(self):
        url = reverse('medicines:add') + f'?from_item={self.item.pk}'
        self.assertEqual(self.client.get(url).status_code, 404)   # prescription still a draft
        rx_services.confirm(self.rx)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.item.verified = False
        self.item.save()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_requires_user_check_and_creates_no_schedule(self):
        rx_services.confirm(self.rx)
        url = reverse('medicines:add')
        data = {'from_item': self.item.pk, 'name': 'Testomycin', 'strength': '10 mg', 'form': 'tablet',
                'unit': 'tablet', 'instructions': '1 tablet twice a day', 'start_date': '2026-11-28',
                'end_date': '', 'stock_quantity': '', 'low_stock_threshold': '', 'notes': ''}
        r = self.client.post(url, data)
        self.assertIn('confirm_details', r.context['form'].errors)
        self.client.post(url, {**data, 'confirm_details': 'on'})
        med = Medication.objects.get()
        self.assertEqual((med.source, med.source_item_id), ('prescription', self.item.pk))
        self.assertIsNotNone(med.details_confirmed_at)
        self.assertEqual(med.schedules.count(), 0)
        # Schedule for a prescription medicine needs an explicit check too.
        r = self.client.post(reverse('medicines:schedule', args=[med.pk]),
                             {'time_of_day': '08:00', 'dose_amount': '1', 'days': ['0']})
        self.assertIn('confirm_schedule', r.context['form'].errors)
        self.client.post(reverse('medicines:schedule', args=[med.pk]),
                         {'time_of_day': '08:00', 'dose_amount': '1', 'days': ['0'], 'confirm_schedule': 'on'})
        self.assertIsNotNone(med.schedules.get().confirmed_at)

    def test_other_users_prescription_item_is_404(self):
        rx_services.confirm(self.rx)
        self.client.force_login(make_user('other@example.test'))
        self.assertEqual(self.client.get(reverse('medicines:add') + f'?from_item={self.item.pk}').status_code, 404)


# ======================================================================
# REST API
# ======================================================================

class ReminderAPITests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.other = make_user('other@example.test')
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def url(self, name, *args):
        return reverse(f'reminders_api:{name}', args=args)

    def test_all_endpoints_require_authentication(self):
        anon = APIClient()
        for url in (self.url('medication-list'), self.url('schedule-list'), self.url('today'),
                    self.url('reminder-history'), self.url('inventory-list'), self.url('notification-list'),
                    self.url('notification-poll')):
            self.assertIn(anon.get(url).status_code, (401, 403), url)
        self.assertIn(anon.post(self.url('reminder-taken', 1)).status_code, (401, 403))

    def test_medication_crud_and_status(self):
        r = self.api.post(self.url('medication-list'), {
            'name': 'Testomycin', 'strength': '10 mg', 'unit': 'tablet', 'start_date': '2026-11-01',
            'stock_quantity': 30, 'low_stock_threshold': 5}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        pk = r.json()['id']
        self.assertEqual(r.json()['stock_quantity'], 30)
        r = self.api.patch(self.url('medication-detail', pk), {'stock_quantity': 1000, 'notes': 'x'}, format='json')
        self.assertEqual(r.json()['stock_quantity'], 30)  # stock only via /inventory/
        r = self.api.patch(self.url('medication-detail', pk), {'status': 'paused'}, format='json')
        self.assertEqual(r.json()['status'], 'paused')
        r = self.api.patch(self.url('medication-detail', pk), {'end_date': '2026-10-01'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.api.put(self.url('medication-detail', pk), {}, format='json').status_code, 405)
        self.assertEqual(self.api.delete(self.url('medication-detail', pk)).status_code, 204)

    def test_source_item_must_be_own_confirmed_and_checked(self):
        rx = rx_services.create_manual(self.other)
        theirs = PrescriptionItem.objects.create(prescription=rx, medicine_name='X', verified=True)
        rx_services.confirm(rx)
        r = self.api.post(self.url('medication-list'), {'name': 'X', 'start_date': '2026-11-01',
                                                        'source_item': theirs.pk, 'confirm_details': True},
                          format='json')
        self.assertEqual(r.status_code, 400)
        mine_rx = rx_services.create_manual(self.user)
        mine = PrescriptionItem.objects.create(prescription=mine_rx, medicine_name='Y', verified=True)
        rx_services.confirm(mine_rx)
        r = self.api.post(self.url('medication-list'), {'name': 'Y', 'start_date': '2026-11-01',
                                                        'source_item': mine.pk}, format='json')
        self.assertIn('confirm_details', r.json())
        r = self.api.post(self.url('medication-list'), {'name': 'Y', 'start_date': '2026-11-01',
                                                        'source_item': mine.pk, 'confirm_details': True},
                          format='json')
        self.assertEqual(r.json()['source'], 'prescription')

    def test_schedules_api(self):
        med = make_med(self.user)
        theirs = make_med(self.other)
        r = self.api.post(self.url('schedule-list'), {'medication': med.pk, 'time_of_day': '08:00',
                                                      'dose_amount': 1, 'weekdays': [0, 2, 4]}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['weekdays'], [0, 2, 4])
        r = self.api.post(self.url('schedule-list'), {'medication': theirs.pk, 'time_of_day': '09:00',
                                                      'dose_amount': 1}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.api.post(self.url('schedule-list'), {'medication': med.pk, 'time_of_day': '08:00',
                                                      'dose_amount': 1}, format='json')
        self.assertEqual(r.status_code, 400)  # duplicate time
        r = self.api.post(self.url('schedule-list'), {'medication': med.pk, 'time_of_day': '09:00',
                                                      'dose_amount': 0}, format='json')
        self.assertEqual(r.status_code, 400)
        their_schedule = add_time(theirs, 7)
        self.assertEqual(self.api.get(self.url('schedule-detail', their_schedule.pk)).status_code, 404)
        self.assertEqual(self.api.delete(self.url('schedule-detail', their_schedule.pk)).status_code, 404)

    def test_today_history_and_actions(self):
        med = make_med(self.user, stock='10')
        add_time(med, 8)
        theirs = make_med(self.other)
        add_time(theirs, 8)
        with frozen(at(2026, 11, 28, 3, 10)):
            services.ensure_doses(self.other)
            today = self.api.get(self.url('today')).json()
            self.assertEqual(today['timezone'], 'Asia/Dushanbe')
            self.assertEqual(len(today['doses']), 1)
            self.assertIn('does not give dosing advice', today['missed_dose_note'])
            pk = today['doses'][0]['id']
            self.assertEqual(today['doses'][0]['state'], 'due')
            r = self.api.post(self.url('reminder-snooze', pk), {'minutes': 30}, format='json')
            self.assertEqual(r.json()['dose']['state'], 'upcoming')
            self.assertEqual(self.api.post(self.url('reminder-snooze', pk), {'minutes': 'x'}, format='json').status_code, 400)
            r = self.api.post(self.url('reminder-taken', pk))
            self.assertTrue(r.json()['changed'])
            self.assertFalse(self.api.post(self.url('reminder-taken', pk)).json()['changed'])
            self.assertEqual(self.api.post(self.url('reminder-skipped', pk)).status_code, 409)
            self.assertTrue(self.api.post(self.url('reminder-undo', pk)).json()['changed'])
            self.assertEqual(self.api.post(self.url('reminder-skipped', pk)).json()['dose']['status'], 'skipped')
            history = self.api.get(self.url('reminder-history'), {'status': 'skipped'}).json()
            self.assertEqual([d['id'] for d in history['results']], [pk])
            self.assertEqual(self.api.get(self.url('reminder-history'), {'status': 'bad'}).status_code, 400)
            their_dose = DoseEvent.objects.get(user=self.other, local_date=datetime.date(2026, 11, 28))
            self.assertEqual(self.api.post(self.url('reminder-taken', their_dose.pk)).status_code, 404)
            self.assertEqual(self.api.get(self.url('reminder-detail', their_dose.pk)).status_code, 404)
        med.refresh_from_db()
        self.assertEqual(med.stock_quantity, Decimal('10'))  # taken then undone

    def test_inventory_api(self):
        med = make_med(self.user, stock='5', threshold='2')
        theirs = make_med(self.other, stock='5')
        rows = self.api.get(self.url('inventory-list')).json()
        self.assertEqual([r['medication'] for r in rows], [med.pk])
        r = self.api.post(self.url('inventory-list'), {'medication': med.pk, 'action': 'set', 'quantity': 1}, format='json')
        self.assertTrue(r.json()['is_low_stock'])
        self.assertTrue(Notification.objects.filter(user=self.user, kind='low_stock').exists())
        self.assertEqual(self.api.post(self.url('inventory-list'), {'medication': med.pk, 'action': 'set',
                                                                     'quantity': -1}, format='json').status_code, 400)
        self.assertEqual(self.api.post(self.url('inventory-list'), {'medication': med.pk, 'action': 'refill',
                                                                     'quantity': 0}, format='json').status_code, 400)
        self.assertEqual(self.api.post(self.url('inventory-list'), {'medication': theirs.pk, 'action': 'set',
                                                                     'quantity': 0}, format='json').status_code, 404)
        log = self.api.get(self.url('inventory-detail', med.pk)).json()
        self.assertEqual([a['reason'] for a in log['adjustments']], ['correction', 'initial'])
        self.assertEqual(self.api.get(self.url('inventory-detail', theirs.pk)).status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.stock_quantity, Decimal('5'))

    def test_session_writes_need_csrf(self):
        med = make_med(self.user)
        client = APIClient(enforce_csrf_checks=True)
        client.login(email='anna@example.test', password=PASSWORD)
        r = client.post(self.url('schedule-list'), {'medication': med.pk, 'time_of_day': '08:00',
                                                    'dose_amount': 1}, format='json')
        self.assertEqual(r.status_code, 403)
