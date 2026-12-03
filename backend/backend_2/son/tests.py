"""Stage 17.1 — Sleep & Recovery tests (synthetic data only)."""

import datetime
import io
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from apps.core.models import AuditLog

from . import rekomendacii as rek
from . import servisy
from .models import PlanSna, ZapisSna

User = get_user_model()
UTC = datetime.timezone.utc
PASSWORD = 'Synthetic-pass-2026!'


def make_user(email='sleep@example.test', born=datetime.date(2003, 5, 10), tz='Asia/Dushanbe', **extra):
    u = User.objects.create_user(email=email, password=PASSWORD, first_name='Syn', last_name='Sleep', **extra)
    u.birth_date, u.timezone = born, tz
    u.save()
    return u


def at(y, mo, d, h, mi=0, tz='Asia/Dushanbe'):
    from zoneinfo import ZoneInfo
    return datetime.datetime(y, mo, d, h, mi, tzinfo=ZoneInfo(tz))


def add(user, start, end, **kw):
    return servisy.sohranit_zapis(user, ZapisSna(sleep_start=start, woke_at=end, **kw))


class AgeTests(TestCase):
    def test_age_and_birthdays(self):
        b = datetime.date(2000, 6, 15)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2026, 6, 14)).years, 25)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2026, 6, 15)).years, 26)
        self.assertIsNone(rek.vozrast_na_datu(b, datetime.date(1999, 1, 1)))            # before birth
        self.assertIsNone(rek.vozrast_na_datu(None, datetime.date(2026, 1, 1)))

    def test_leap_year_birthday(self):
        b = datetime.date(2004, 2, 29)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2025, 2, 28)).years, 20)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2025, 3, 1)).years, 21)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2028, 2, 29)).years, 24)

    def test_infant_months_and_labels(self):
        b = datetime.date(2026, 1, 31)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2026, 2, 28)).months, 0)
        self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2026, 3, 31)).months, 2)
        with translation.override('en'):
            self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2026, 3, 31)).label(), '2 months')
            self.assertEqual(rek.vozrast_na_datu(b, datetime.date(2026, 2, 10)).label(), '1 week')
            self.assertEqual(rek.vozrast_na_datu(datetime.date(2000, 1, 1), datetime.date(2026, 1, 1)).label(), '26 years')

    def test_age_uses_profile_timezone(self):
        u = make_user(born=datetime.date(2000, 12, 2), tz='Pacific/Kiritimati')   # UTC+14
        now = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=UTC)                   # already 2 Dec there
        self.assertEqual(rek.rasschitat_vozrast(u, now).years, 26)
        u.timezone = 'Pacific/Pago_Pago'                                          # UTC−11: still 1 Dec
        self.assertEqual(rek.rasschitat_vozrast(u, now).years, 25)

    def test_future_birth_date_rejected_by_profile_form(self):
        u = make_user()
        self.client.force_login(u)
        future = (timezone.localdate() + datetime.timedelta(days=3)).isoformat()
        r = self.client.post(reverse('accounts:profile'), {'first_name': 'A', 'last_name': 'B', 'birth_date': future,
                                                           'timezone': 'UTC', 'language': 'en'})
        self.assertEqual(r.status_code, 200)
        u.refresh_from_db()
        self.assertEqual(u.birth_date, datetime.date(2003, 5, 10))


class RecommendationTests(TestCase):
    def rec(self, years=0, months=None):
        months = years * 12 if months is None else months
        return rek.rekomendaciya_dlya_vozrasta(rek.Vozrast(years=years, months=months, days=months * 30))

    def test_categories_and_ranges(self):
        cases = [((0, 1), 'newborn', 14, 17), ((0, 4), 'infant', 12, 16), ((1, 12), 'toddler', 11, 14),
                 ((2, 35), 'toddler', 11, 14), ((3, 36), 'preschool', 10, 13), ((6, 72), 'school', 9, 12),
                 ((13, 156), 'teen', 8, 10), ((17, 204), 'teen', 8, 10), ((61, 732), 'adult', 7, 9),
                 ((65, 780), 'older_adult', 7, 8)]
        for (y, m), cat, lo, hi in cases:
            r = self.rec(y, m)
            self.assertEqual((r.category, r.min_hours, r.max_hours), (cat, lo, hi), (y, m))

    def test_adults_have_minimum_only(self):
        for y, cat in ((18, 'young_adult'), (23, 'young_adult'), (26, 'adult'), (60, 'adult')):
            r = self.rec(y)
            self.assertEqual((r.category, r.min_hours, r.max_hours), (cat, 7, None))
            self.assertEqual((r.plan_min, r.plan_max), (7, 9))                     # NSF planning range, labelled
            self.assertIn('nsf_2015', r.sources)
            self.assertIsNone(rek.sravnit_s_normoy(11 * 60, r) == 'above' or None)        # no invented maximum
            self.assertEqual(rek.sravnit_s_normoy(11 * 60, r), 'within')
            self.assertEqual(rek.sravnit_s_normoy(6 * 60 + 50, r), 'below')

    def test_children_include_naps_and_no_bedtime_calculator(self):
        for y, m in ((0, 2), (0, 8), (2, 30), (4, 50)):
            r = self.rec(y, m)
            self.assertTrue(r.includes_naps)
            self.assertFalse(r.schedule_supported)
        u = make_user(born=datetime.date.today() - datetime.timedelta(days=200))
        plan = PlanSna(user=u, wake_time=datetime.time(7, 0))
        self.assertIsNone(rek.raschet_raspisaniya(u, plan, rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(u))))

    def test_target_within_planning_range_only(self):
        r = self.rec(23)
        self.assertEqual(rek.cel_v_minutah(PlanSna(target_minutes=None), r), 480)
        self.assertEqual(rek.cel_v_minutah(PlanSna(target_minutes=450), r), 450)
        self.assertEqual(rek.cel_v_minutah(PlanSna(target_minutes=600), r), 480)     # outside → default
        self.assertIsNone(rek.cel_v_minutah(PlanSna(), None))

    def test_spec_example_schedule(self):
        u = make_user(born=datetime.date(2003, 5, 10))
        plan = PlanSna(user=u, wake_time=datetime.time(7, 0), target_minutes=480, fall_asleep_minutes=15)
        now = at(2026, 12, 1, 15)
        s = rek.raschet_raspisaniya(u, plan, rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(u, now)), now)
        self.assertEqual(s.wake.strftime('%d %H:%M'), '02 07:00')
        self.assertEqual(s.onset.strftime('%d %H:%M'), '01 23:00')
        self.assertEqual(s.bedtime.strftime('%H:%M'), '22:45')
        self.assertEqual((s.onset_earliest.strftime('%H:%M'), s.onset_latest.strftime('%H:%M')), ('22:00', '00:00'))
        self.assertFalse(s.daytime)

    def test_night_shift_and_dst(self):
        u = make_user(tz='Europe/Berlin')
        plan = PlanSna(user=u, wake_time=datetime.time(15, 0), target_minutes=480, fall_asleep_minutes=0)
        now = at(2026, 12, 1, 16, tz='Europe/Berlin')
        s = rek.raschet_raspisaniya(u, plan, rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(u, now)), now)
        self.assertEqual(s.onset.strftime('%H:%M'), '07:00')
        self.assertTrue(s.daytime)
        # Night of the spring DST change (29 Mar 2026, 02:00→03:00): 8 real hours before 07:00 is 22:00.
        plan.wake_time = datetime.time(7, 0)
        now = at(2026, 3, 28, 20, tz='Europe/Berlin')
        s = rek.raschet_raspisaniya(u, plan, rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(u, now)), now)
        self.assertEqual(s.onset.strftime('%d %H:%M'), '28 22:00')

    def test_missing_wake_time_or_birth_date(self):
        u = make_user(born=None)
        s = servisy.svodka(u)
        self.assertTrue(s['needs_birth_date'])
        self.assertIsNone(s['rec'])
        u2 = make_user('b@example.test')
        s2 = servisy.svodka(u2)
        self.assertTrue(s2['needs_wake_time'])
        self.assertIsNone(s2['schedule'])


class DiaryTests(TestCase):
    def setUp(self):
        self.u = make_user()
        self.now = timezone.now()

    def test_overnight_duration_awake_and_day_attribution(self):
        r = add(self.u, at(2026, 11, 20, 23, 30), at(2026, 11, 21, 7, 0), awake_minutes=20, quality=4)
        self.assertEqual(r.duration_minutes, 7 * 60 + 30 - 20)
        self.assertEqual(r.local_date, datetime.date(2026, 11, 21))
        self.assertTrue(AuditLog.objects.filter(action='sleep_record_create', metadata__record_id=r.pk).exists())
        self.assertNotIn('notes', str(AuditLog.objects.filter(action='sleep_record_create').values_list('metadata')))

    def test_dst_duration_uses_real_time(self):
        u = make_user('dst@example.test', tz='Europe/Berlin')
        r = add(u, at(2026, 3, 28, 23, tz='Europe/Berlin'), at(2026, 3, 29, 7, tz='Europe/Berlin'))
        self.assertEqual(r.duration_minutes, 7 * 60)            # the clock skipped an hour

    def test_naps_multiple_and_daily_total(self):
        add(self.u, at(2026, 11, 20, 23), at(2026, 11, 21, 6))
        add(self.u, at(2026, 11, 21, 13), at(2026, 11, 21, 13, 40), sleep_type='nap')
        add(self.u, at(2026, 11, 21, 17), at(2026, 11, 21, 17, 20), sleep_type='nap')
        stats = servisy.statistika(self.u, datetime.date(2026, 11, 21), datetime.date(2026, 11, 21), now=at(2026, 11, 22, 9))
        self.assertEqual(stats['total_minutes'], 7 * 60 + 60)
        self.assertEqual((stats['naps'], stats['nap_avg_minutes'], stats['nap_days']), (2, 30, 1))

    def test_validation_rules(self):
        def errs(start, end, awake=0):
            return servisy.proverit_zapis(self.u, start, end, awake, now=at(2026, 11, 25, 12))
        self.assertIn('woke_at', errs(at(2026, 11, 21, 7), at(2026, 11, 21, 6)))              # wake before start
        self.assertIn('woke_at', errs(at(2026, 11, 21, 7), at(2026, 11, 21, 7, 5)))           # too short
        self.assertIn('woke_at', errs(at(2026, 11, 20, 7), at(2026, 11, 21, 8)))              # > 24 h
        self.assertIn('woke_at', errs(at(2026, 11, 25, 23), at(2026, 11, 26, 7)))             # future
        self.assertIn('awake_minutes', errs(at(2026, 11, 21, 0), at(2026, 11, 21, 1), 60))    # awake ≥ interval
        self.assertEqual(errs(at(2026, 11, 21, 0), at(2026, 11, 21, 7), 30), {})

    def test_overlap_and_duplicate_rejected(self):
        add(self.u, at(2026, 11, 20, 23), at(2026, 11, 21, 7))
        with self.assertRaises(ValidationError):
            add(self.u, at(2026, 11, 21, 6), at(2026, 11, 21, 9))                # overlaps
        with self.assertRaises(ValidationError):
            add(self.u, at(2026, 11, 20, 23), at(2026, 11, 21, 7))               # duplicate
        add(self.u, at(2026, 11, 21, 7), at(2026, 11, 21, 7, 30), sleep_type='nap')   # touching is fine
        other = make_user('other@example.test')
        add(other, at(2026, 11, 20, 23), at(2026, 11, 21, 7))                    # another profile: independent

    def test_db_constraints(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            ZapisSna.objects.create(user=self.u, sleep_start=at(2026, 11, 21, 7), woke_at=at(2026, 11, 21, 6),
                                       duration_minutes=0, local_date=datetime.date(2026, 11, 21))
        with self.assertRaises(IntegrityError), transaction.atomic():
            ZapisSna.objects.create(user=self.u, sleep_start=at(2026, 11, 21, 1), woke_at=at(2026, 11, 21, 6),
                                       duration_minutes=300, local_date=datetime.date(2026, 11, 21), quality=6)

    def test_web_crud_and_quality_validation(self):
        self.client.force_login(self.u)
        start, end = (timezone.localtime(self.now - datetime.timedelta(hours=h), timezone=servisy.chasovoy_poyas(self.u))
                      for h in (9, 1))
        fmt = lambda d: d.strftime('%Y-%m-%dT%H:%M')
        data = {'sleep_type': 'main', 'sleep_start': fmt(start), 'woke_at': fmt(end), 'awake_minutes': '10',
                'quality': '7', 'notes': '<script>alert(1)</script>'}
        r = self.client.post(reverse('sleep:record_add'), data)
        self.assertEqual(r.status_code, 200)                                     # quality 7 refused
        data['quality'] = '4'
        r = self.client.post(reverse('sleep:record_add'), data)
        self.assertRedirects(r, reverse('sleep:dashboard'))
        rec = ZapisSna.objects.get(user=self.u)
        self.assertEqual(rec.duration_minutes, 8 * 60 - 10)
        page = self.client.get(reverse('sleep:dashboard'))
        self.assertNotContains(page, '<script>alert(1)</script>')
        data['awake_minutes'] = '0'
        r = self.client.post(reverse('sleep:record_edit', args=[rec.pk]), data)
        rec.refresh_from_db()
        self.assertEqual(rec.duration_minutes, 8 * 60)
        self.assertEqual(self.client.get(reverse('sleep:record_delete', args=[rec.pk])).status_code, 200)
        self.client.post(reverse('sleep:record_delete', args=[rec.pk]))
        self.assertFalse(ZapisSna.objects.filter(pk=rec.pk).exists())

    def test_missing_days_not_zero(self):
        add(self.u, at(2026, 11, 20, 23), at(2026, 11, 21, 5))               # 6 h, below 7 h
        add(self.u, at(2026, 11, 22, 23), at(2026, 11, 23, 7, 30))          # 8.5 h
        stats = servisy.statistika(self.u, datetime.date(2026, 11, 20), datetime.date(2026, 11, 26), now=at(2026, 11, 27, 9))
        self.assertEqual((stats['recorded_days'], stats['missing_days']), (2, 5))
        self.assertEqual(stats['avg_minutes'], (360 + 510) // 2)
        self.assertEqual((stats['min_day_minutes'], stats['max_day_minutes']), (360, 510))
        self.assertEqual((stats['below_days'], stats['within_days'], stats['above_days']), (1, 1, 0))
        daily = servisy.dannye_grafikov(stats)['daily']
        self.assertEqual(len(daily), 7)
        self.assertEqual(sum(1 for d in daily if d['v'] is None), 5)          # gaps, never 0

    def test_nap_only_day_is_incomplete_not_short(self):
        add(self.u, at(2026, 11, 20, 23), at(2026, 11, 21, 7))
        add(self.u, at(2026, 11, 22, 14), at(2026, 11, 22, 15), sleep_type='nap')      # a day with only a nap
        stats = servisy.statistika(self.u, datetime.date(2026, 11, 21), datetime.date(2026, 11, 22), now=at(2026, 11, 23, 9))
        self.assertEqual((stats['within_days'], stats['below_days'], stats['incomplete_days']), (1, 0, 1))
        with mock.patch('django.utils.timezone.now', return_value=at(2026, 11, 23, 9)):
            s = servisy.svodka(self.u)
        self.assertEqual((s['last'].sleep_type, s['last_day_total'], s['last_status']), ('main', 480, 'within'))

    def test_last_night_prefill_after_midnight(self):
        PlanSna.objects.create(user=self.u, wake_time=datetime.time(7, 0))
        self.client.force_login(self.u)
        with mock.patch('django.utils.timezone.now', return_value=at(2026, 12, 2, 0, 20)):
            r = self.client.get(reverse('sleep:record_add') + '?last_night=1')
        self.assertContains(r, 'value="2026-12-01T07:00"')          # yesterday's wake-up, never "now"
        self.assertContains(r, 'value="2026-11-30T23:00"')

    def test_historical_age_categories(self):
        u = make_user('kid@example.test', born=datetime.date(2013, 11, 22))  # turns 13 on 22 Nov 2026
        add(u, at(2026, 11, 20, 21), at(2026, 11, 21, 5, 30))               # 8.5 h at age 12: below 9
        add(u, at(2026, 11, 22, 21), at(2026, 11, 23, 5, 30))               # 8.5 h at age 13: within 8–10
        stats = servisy.statistika(u, datetime.date(2026, 11, 21), datetime.date(2026, 11, 23), now=at(2026, 11, 24, 9))
        self.assertEqual({d['date'].day: d['class'] for d in stats['days'] if d['class']}, {21: 'below', 23: 'within'})

    def test_quality_and_consistency(self):
        for day, (bed_h, q) in enumerate([(23, 4), (0, 3), (23, 5)]):
            start = at(2026, 11, 20 + day, bed_h) if bed_h else at(2026, 11, 21 + day, 0)
            add(self.u, start, start + datetime.timedelta(hours=7), quality=q)
        stats = servisy.statistika(self.u, datetime.date(2026, 11, 20), datetime.date(2026, 11, 24), now=at(2026, 11, 25, 9))
        self.assertEqual(stats['quality_avg'], 4.0)
        self.assertEqual(stats['bedtime_mean'], '23:20')                   # circular mean across midnight
        self.assertLess(stats['bedtime_sd'], 40)


class PageAndApiTests(TestCase):
    def setUp(self):
        self.u = make_user()
        self.client.force_login(self.u)

    def test_pages_render_in_three_languages(self):
        add(self.u, timezone.now() - datetime.timedelta(hours=9), timezone.now() - datetime.timedelta(hours=1), quality=3)
        for lang, word in (('en', 'Sleep &amp; Recovery'), ('ru', 'Сон и восстановление'), ('tg', 'Хоб ва барқароршавӣ')):
            self.u.language = lang
            self.u.save()
            for name in ('sleep:dashboard', 'sleep:records', 'sleep:record_add', 'sleep:settings', 'core:dashboard',
                         'analytics:sleep', 'analytics:dashboard'):
                r = self.client.get(reverse(name))
                self.assertEqual(r.status_code, 200, (lang, name))
            self.assertContains(self.client.get(reverse('sleep:dashboard')), word)

    def test_sidebar_order_after_my_health(self):
        from apps.core.navigation import SECTIONS
        keys = [s['key'] for s in SECTIONS]
        self.assertEqual(keys.index('sleep'), keys.index('my-health') + 1)
        r = self.client.get(reverse('sleep:dashboard'))
        self.assertContains(r, 'nav-item is-active" href="/app/sleep/"')

    def test_empty_and_missing_profile_states(self):
        u = make_user('nobirth@example.test', born=None)
        self.client.force_login(u)
        r = self.client.get(reverse('sleep:dashboard'))
        self.assertContains(r, 'Add a date of birth')
        self.assertContains(r, 'No sleep records yet')
        self.assertNotContains(r, 'sleep-chart-data')                        # no fabricated progress or charts
        self.assertContains(self.client.get(reverse('core:dashboard')), 'Add a date of birth')

    def test_settings_and_target_choices(self):
        r = self.client.post(reverse('sleep:settings'), {'wake_time': '07:00', 'fall_asleep_minutes': '15', 'target': '450',
                                                         'usual_hours': '6.5', 'activity_level': 'moderate',
                                                         'work_schedule': 'day', 'prepare_lead_minutes': '30',
                                                         'remind_bedtime': 'on'})
        self.assertRedirects(r, reverse('sleep:dashboard'))
        plan = PlanSna.objects.get(user=self.u)
        self.assertEqual((plan.target_minutes, plan.usual_minutes, plan.wake_time), (450, 390, datetime.time(7, 0)))
        r = self.client.post(reverse('sleep:settings'), {'fall_asleep_minutes': '15', 'prepare_lead_minutes': '30',
                                                         'remind_wake': 'on'})
        self.assertEqual(r.status_code, 200)                                 # reminders need a wake time
        r = self.client.post(reverse('sleep:settings'), {'wake_time': '07:00', 'fall_asleep_minutes': '15',
                                                         'prepare_lead_minutes': '30', 'target': '700'})
        self.assertEqual(r.status_code, 200)                                 # outside planning range

    def test_api_crud_no_put_and_idor(self):
        base = '/api/v1/sleep/records/'
        start = (timezone.now() - datetime.timedelta(hours=8)).isoformat()
        end = (timezone.now() - datetime.timedelta(minutes=30)).isoformat()
        r = self.client.post(base, {'sleep_start': start, 'woke_at': end, 'quality': 4}, content_type='application/json')
        self.assertEqual(r.status_code, 201, r.content)
        pk = r.json()['id']
        self.assertEqual(r.json()['duration_minutes'], 450)
        self.assertEqual(self.client.put(f'{base}{pk}/', {}, content_type='application/json').status_code, 405)
        r = self.client.patch(f'{base}{pk}/', {'awake_minutes': 30}, content_type='application/json')
        self.assertEqual(r.json()['duration_minutes'], 420)
        r = self.client.post(base, {'sleep_start': start, 'woke_at': end}, content_type='application/json')
        self.assertEqual(r.status_code, 400)                                 # overlap
        for path in ('recommendation/', 'summary/', 'analytics/?period=7d', 'preferences/'):
            self.assertEqual(self.client.get('/api/v1/sleep/' + path).status_code, 200, path)
        self.assertEqual(self.client.get('/api/v1/sleep/analytics/?period=bad').status_code, 400)
        r = self.client.patch('/api/v1/sleep/preferences/', {'wake_time': '06:30', 'target_minutes': 480},
                              content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.patch('/api/v1/sleep/preferences/', {'target_minutes': 900},
                                           content_type='application/json').status_code, 400)
        intruder = make_user('intruder@example.test')
        self.client.force_login(intruder)
        self.assertEqual(self.client.get(f'{base}{pk}/').status_code, 404)
        self.assertEqual(self.client.delete(f'{base}{pk}/').status_code, 404)
        self.assertEqual(self.client.get(reverse('sleep:record_edit', args=[pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('sleep:record_delete', args=[pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(base).status_code, 403)
        self.assertEqual(self.client.get(reverse('sleep:dashboard')).status_code, 302)

    def test_csrf_enforced(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.u)
        self.assertEqual(c.post('/api/v1/sleep/records/', {}, content_type='application/json').status_code, 403)
        self.assertEqual(c.post(reverse('sleep:settings'), {}).status_code, 403)

    def test_private_caching_and_admin_not_registered(self):
        r = self.client.get(reverse('sleep:dashboard'))
        self.assertIn('no-store', r['Cache-Control'])
        from django.contrib import admin
        self.assertFalse(admin.site.is_registered(ZapisSna))
        self.assertFalse(admin.site.is_registered(PlanSna))

    def test_suspended_account_loses_access(self):
        self.u.is_active = False
        self.u.save()
        self.assertNotEqual(self.client.get(reverse('sleep:dashboard')).status_code, 200)


class FamilyAndExportTests(TestCase):
    def setUp(self):
        from apps.family import services as family
        self.family = family
        self.owner = make_user('owner@example.test')
        self.child = family.create_member(self.owner, {
            'full_name': 'Kid Synthetic', 'date_of_birth': datetime.date(2019, 3, 1), 'relationship': 'son',
            'authority_basis': 'parent_guardian', 'authority_confirmed': True, 'timezone': 'Asia/Dushanbe',
            'sex': 'male', 'blood_type': '', 'allergies': '', 'chronic_conditions': ''})
        self.kid = self.child.profile_user
        add(self.owner, at(2026, 11, 20, 23), at(2026, 11, 21, 7))
        add(self.kid, at(2026, 11, 20, 20), at(2026, 11, 21, 7))

    def h(self, member=None):
        return {'HTTP_X_PROFILE_ID': str((member or self.child).pk)}

    def test_separate_profiles_and_recommendations(self):
        self.client.force_login(self.owner)
        own = self.client.get('/api/v1/sleep/recommendation/').json()
        kid = self.client.get('/api/v1/sleep/recommendation/', **self.h()).json()
        self.assertEqual(own['recommendation']['category'], 'young_adult')
        self.assertEqual(kid['recommendation']['category'], 'school')
        self.assertEqual(len(self.client.get('/api/v1/sleep/records/', **self.h()).json()['results']), 1)
        kid_pk = ZapisSna.objects.get(user=self.kid).pk
        self.assertEqual(self.client.get(f'/api/v1/sleep/records/{kid_pk}/').status_code, 404)   # own context ≠ kid

    def test_viewer_read_only_and_revocation(self):
        viewer = make_user('viewer@example.test')
        access = self._grant(viewer, 'viewer')
        self.client.force_login(viewer)
        self.assertEqual(self.client.get('/api/v1/sleep/records/', **self.h()).status_code, 200)
        r = self.client.post('/api/v1/sleep/records/', {'sleep_start': '2026-11-22T20:00:00Z', 'woke_at': '2026-11-23T05:00:00Z'},
                             content_type='application/json', **self.h())
        self.assertEqual(r.status_code, 403)
        self.family.revoke_access(self.owner, access) if hasattr(self.family, 'revoke_access') else access.delete()
        self.assertEqual(self.client.get('/api/v1/sleep/records/', **self.h()).status_code, 404)

    def test_export_requires_permission(self):
        viewer = make_user('viewer2@example.test')
        access = self._grant(viewer, 'editor')
        self.client.force_login(viewer)
        url = reverse('analytics:export_csv', args=['sleep']) + '?period=custom&start=2026-11-01&end=2026-11-30'
        session = self.client.session
        from apps.family.middleware import SESSION_KEY
        session[SESSION_KEY] = self.child.pk
        session.save()
        self.assertEqual(self.client.get(url).status_code, 403)
        self.family.set_export_permission(self.owner, access, True)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'attributed_date', r.content)

    def test_owner_csv_and_pdf_and_formula_protection(self):
        r = ZapisSna.objects.get(user=self.owner)
        r.notes = '=HYPERLINK("http://x")'
        r.save()
        self.client.force_login(self.owner)
        q = '?period=custom&start=2026-11-01&end=2026-11-30'
        csv = self.client.get(reverse('analytics:export_csv', args=['sleep']) + q)
        self.assertEqual(csv.status_code, 200)
        self.assertIn("'=HYPERLINK", csv.content.decode('utf-8-sig'))
        pdf = self.client.get(reverse('analytics:report_pdf') + q + '&sections=sleep')
        self.assertEqual(pdf.status_code, 200, pdf.content[:200])
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        preview = self.client.get(reverse('analytics:report') + q + '&submitted=1&sections=sleep')
        self.assertContains(preview, 'Sleep &amp; Recovery')
        self.assertNotContains(preview, 'HYPERLINK')                        # notes are not in reports
        log = AuditLog.objects.filter(action='report_export').values_list('metadata', flat=True)
        self.assertNotIn('HYPERLINK', str(list(log)))

    def test_admin_roles_cannot_read_sleep(self):
        from apps.accounts.testing import verified_client
        admin = make_user('admin17@example.test', is_staff=True, is_superuser=True)
        c = verified_client(admin)
        for path in ('/management/', '/management/users/', '/management/analytics/', '/management/audit/'):
            r = c.get(path)
            self.assertNotContains(r, 'Synthetic note', status_code=r.status_code)
        pk = ZapisSna.objects.get(user=self.owner).pk
        self.assertEqual(c.get(f'/api/v1/sleep/records/{pk}/').status_code, 404)
        self.assertEqual(c.get(f'/admin/sleep/sleeprecord/{pk}/change/').status_code, 404)

    def _grant(self, grantee, role):
        from apps.family.models import FamilyAccess
        return FamilyAccess.objects.create(member=self.child, grantee=grantee, role=role,
                                           status=FamilyAccess.Status.GRANTED, granted_by=self.owner)


@override_settings(NOTIFICATIONS_MAX_PER_HOUR=100)
class NotificationTests(TestCase):
    def setUp(self):
        self.u = make_user()
        self.plan = PlanSna.objects.create(user=self.u, wake_time=datetime.time(7, 0), target_minutes=480,
                                             fall_asleep_minutes=15, remind_prepare=True, remind_bedtime=True,
                                             remind_wake=True, remind_record=True, remind_weekly=True)

    def run_at(self, when):
        from apps.notifications import scheduler
        with mock.patch('django.utils.timezone.now', return_value=when):
            scheduler.produce(when)

    def kinds(self):
        from apps.notifications.models import Notification
        return sorted(Notification.objects.filter(recipient=self.u, category='sleep').values_list('kind', flat=True))

    def test_reminders_generated_once_with_correct_times(self):
        self.run_at(at(2026, 12, 1, 22, 20))          # prepare 22:15, bedtime 22:45 → only prepare is due
        self.assertEqual(self.kinds(), ['sleep_prepare'])
        self.run_at(at(2026, 12, 1, 22, 21))
        self.run_at(at(2026, 12, 1, 22, 50))
        self.run_at(at(2026, 12, 2, 7, 1))
        self.run_at(at(2026, 12, 2, 7, 20))
        self.assertEqual(self.kinds(), ['sleep_bedtime', 'sleep_prepare', 'sleep_record', 'sleep_wake'])
        self.run_at(at(2026, 12, 2, 7, 25))            # idempotent
        self.assertEqual(len(self.kinds()), 4)

    def test_preferences_quiet_hours_and_changes(self):
        from apps.notifications.services import get_settings, set_preference
        prefs = get_settings(self.u)
        prefs.quiet_hours_enabled, prefs.quiet_start, prefs.quiet_end = True, datetime.time(22, 0), datetime.time(23, 0)
        prefs.save()
        self.run_at(at(2026, 12, 1, 22, 20))
        self.assertEqual(self.kinds(), [])              # inside quiet hours
        set_preference(self.u, 'sleep', in_app=False)
        self.run_at(at(2026, 12, 2, 7, 5))
        self.assertEqual(self.kinds(), [])              # category switched off
        set_preference(self.u, 'sleep', in_app=True)
        self.plan.remind_wake = False
        self.plan.wake_time = datetime.time(8, 0)       # schedule change
        self.plan.save()
        self.run_at(at(2026, 12, 2, 7, 5))
        self.assertEqual(self.kinds(), [])
        self.run_at(at(2026, 12, 2, 8, 16))
        self.assertEqual(self.kinds(), ['sleep_record'])

    def test_weekly_summary_and_suspension(self):
        self.run_at(at(2026, 12, 6, 11))                # Sunday
        self.assertIn('sleep_weekly', self.kinds())
        self.u.is_active = False
        self.u.save()
        from apps.notifications.models import Notification
        before = Notification.objects.count()
        self.run_at(at(2026, 12, 7, 7, 5))
        self.assertEqual(Notification.objects.count(), before)

    def test_family_revocation_stops_reminders(self):
        from apps.family import services as family
        from apps.family.models import FamilyAccess
        owner = make_user('o2@example.test')
        member = family.create_member(owner, {
            'full_name': 'Kid Two', 'date_of_birth': datetime.date(2016, 1, 1), 'relationship': 'son',
            'authority_basis': 'parent_guardian', 'authority_confirmed': True, 'timezone': 'Asia/Dushanbe',
            'sex': 'male', 'blood_type': '', 'allergies': '', 'chronic_conditions': ''})
        PlanSna.objects.create(user=member.profile_user, wake_time=datetime.time(7, 0), remind_record=True)
        editor = make_user('ed@example.test')
        acc = FamilyAccess.objects.create(member=member, grantee=editor, role='editor', status='granted', granted_by=owner)
        from apps.notifications.services import get_settings
        s = get_settings(editor)
        s.family_notifications = True
        s.save()
        from apps.notifications.models import Notification
        self.run_at(at(2026, 12, 2, 7, 16))
        self.assertTrue(Notification.objects.filter(recipient=editor, category='sleep').exists())
        acc.revoked_at = timezone.now()
        acc.save()
        self.run_at(at(2026, 12, 3, 7, 16))
        self.assertEqual(Notification.objects.filter(recipient=editor, category='sleep').count(), 1)
        self.assertEqual(Notification.objects.filter(recipient=owner, category='sleep').count(), 2)
