"""Stage 3 — Personal Health. All values are synthetic test data."""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import AuditLog

from . import services
from .models import HealthProfile, Measurement, MeasurementRevision

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
Kind = Measurement.Kind


def make_user(email='anna@example.test', **extra):
    extra.setdefault('first_name', 'Anna')
    extra.setdefault('last_name', 'Tester')
    return User.objects.create_user(email=email, password=PASSWORD, **extra)


def ago(days=0, hours=0):
    return timezone.now() - datetime.timedelta(days=days, hours=hours)


def add(user, kind, value, value2=None, when=None, **extra):
    return services.create_measurement(user, kind=kind, value=Decimal(str(value)),
                                       value2=None if value2 is None else Decimal(str(value2)),
                                       measured_at=when or ago(hours=1), **extra)


def local_input(dt):
    return timezone.localtime(dt).strftime('%Y-%m-%dT%H:%M')


class MeasurementModelTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_unit_is_set_from_kind_and_extra_fields_cleared(self):
        m = add(self.user, Kind.WEIGHT, 72.4, value2=10, activity_type='walking')
        self.assertEqual(m.unit, 'kg')
        self.assertIsNone(m.value2)
        self.assertEqual(m.activity_type, '')
        self.assertEqual(add(self.user, Kind.TEMPERATURE, 36.6).unit, '°C')
        self.assertEqual(add(self.user, Kind.SLEEP, 7.5).unit, 'h')

    def test_blood_pressure_display(self):
        m = add(self.user, Kind.BLOOD_PRESSURE, 121, 79)
        self.assertEqual(m.display_value, '121/79')
        self.assertEqual(m.unit, 'mmHg')

    def test_health_profile_unconfirmed_without_blood_type(self):
        profile = HealthProfile.objects.create(user=self.user, blood_type='', blood_type_confirmed=True)
        self.assertFalse(profile.blood_type_confirmed)


class MeasurementWebTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def post_add(self, **data):
        payload = {'kind': 'weight', 'value': '72.5', 'measured_at': local_input(ago(hours=2)),
                   'comment': ''}
        payload.update(data)
        return self.client.post(reverse('health:measurement_add'), payload)

    def test_create_measurement_with_history_and_audit(self):
        response = self.post_add(comment='after breakfast')
        self.assertRedirects(response, reverse('health:overview'))
        m = Measurement.objects.get(user=self.user)
        self.assertEqual(m.value, Decimal('72.5'))
        self.assertEqual(m.comment, 'after breakfast')
        rev = MeasurementRevision.objects.get(measurement=m)
        self.assertEqual(rev.action, 'created')
        audit = AuditLog.objects.get(action='measurement_create')
        self.assertEqual(audit.metadata['kind'], 'weight')
        self.assertNotIn('72.5', str(audit.metadata))  # values are never in the audit log

    def test_all_kinds_can_be_created(self):
        cases = [
            {'kind': 'height', 'value': '172'},
            {'kind': 'weight', 'value': '70.2'},
            {'kind': 'blood_pressure', 'value': '120', 'value2': '80'},
            {'kind': 'pulse', 'value': '64'},
            {'kind': 'temperature', 'value': '36.7'},
            {'kind': 'sleep', 'value': '7.5'},
            {'kind': 'activity', 'value': '45', 'activity_type': 'walking'},
        ]
        for case in cases:
            response = self.post_add(**case)
            self.assertEqual(response.status_code, 302, (case, response.content[:300]))
        self.assertEqual(Measurement.objects.filter(user=self.user).count(), 7)
        self.assertEqual(Measurement.objects.get(kind='activity').activity_type, 'walking')

    def test_validation_rejects_implausible_values(self):
        bad = [
            ({'value': '700'}, 'value'),
            ({'kind': 'blood_pressure', 'value': '80', 'value2': '120'}, 'value2'),
            ({'kind': 'blood_pressure', 'value': '120'}, 'value2'),
            ({'kind': 'pulse', 'value': '72.5'}, 'value'),
            ({'kind': 'temperature', 'value': '52'}, 'value'),
            ({'kind': 'sleep', 'value': '30'}, 'value'),
            ({'measured_at': local_input(timezone.now() + datetime.timedelta(days=1))}, 'measured_at'),
            ({'value': ''}, 'value'),
        ]
        for data, field in bad:
            response = self.post_add(**data)
            self.assertEqual(response.status_code, 200, data)
            self.assertIn(field, response.context['form'].errors, data)
        self.assertFalse(Measurement.objects.exists())

    def test_edit_keeps_previous_values_in_history(self):
        m = add(self.user, Kind.WEIGHT, 72.5)
        response = self.client.post(reverse('health:measurement_edit', args=[m.pk]), {
            'value': '71.9', 'measured_at': local_input(m.measured_at), 'comment': 'scale fixed'})
        self.assertRedirects(response, reverse('health:measurements'))
        m.refresh_from_db()
        self.assertEqual(m.value, Decimal('71.9'))
        revisions = list(MeasurementRevision.objects.filter(measurement_ref=m.pk).order_by('id'))
        self.assertEqual([r.action for r in revisions], ['created', 'updated'])
        self.assertEqual(revisions[0].snapshot['value'], '72.50')
        self.assertEqual(sorted(revisions[1].changed_fields), ['comment', 'value'])

    def test_edit_cannot_change_kind(self):
        m = add(self.user, Kind.WEIGHT, 72.5)
        self.client.post(reverse('health:measurement_edit', args=[m.pk]), {
            'kind': 'pulse', 'value': '73', 'measured_at': local_input(m.measured_at)})
        m.refresh_from_db()
        self.assertEqual(m.kind, 'weight')

    def test_delete_requires_post_and_keeps_history(self):
        m = add(self.user, Kind.PULSE, 64)
        self.assertEqual(self.client.get(reverse('health:measurement_delete', args=[m.pk])).status_code, 200)
        self.assertTrue(Measurement.objects.filter(pk=m.pk).exists())
        self.client.post(reverse('health:measurement_delete', args=[m.pk]))
        self.assertFalse(Measurement.objects.filter(pk=m.pk).exists())
        deleted = MeasurementRevision.objects.get(measurement_ref=m.pk, action='deleted')
        self.assertIsNone(deleted.measurement)
        page = self.client.get(reverse('health:measurement_history', args=[m.pk]))
        self.assertContains(page, 'This measurement has been deleted.')

    def test_list_filters_by_kind_and_period(self):
        add(self.user, Kind.WEIGHT, 72, when=ago(days=2))
        add(self.user, Kind.WEIGHT, 74, when=ago(days=40))
        add(self.user, Kind.PULSE, 60, when=ago(days=1))
        url = reverse('health:measurements')
        self.assertEqual(self.client.get(url).context['page'].paginator.count, 3)
        self.assertEqual(self.client.get(url, {'kind': 'weight'}).context['page'].paginator.count, 2)
        self.assertEqual(self.client.get(url, {'kind': 'weight', 'period': '30'})
                         .context['page'].paginator.count, 1)
        self.assertEqual(self.client.get(url, {'period': '7'}).context['page'].paginator.count, 2)

    def test_unsafe_next_parameter_is_ignored(self):
        m = add(self.user, Kind.PULSE, 64)
        page = self.client.get(reverse('health:measurement_delete', args=[m.pk]),
                               {'next': 'javascript:alert(1)'})
        self.assertNotContains(page, 'javascript:')
        response = self.client.post(reverse('health:measurement_delete', args=[m.pk]),
                                    {'next': 'https://evil.example/'})
        self.assertRedirects(response, reverse('health:measurements'))

    def test_health_profile_save_and_validation(self):
        url = reverse('health:profile')
        response = self.client.post(url, {'sex': 'unspecified', 'blood_type': '',
                                          'blood_type_confirmed': 'on'})
        self.assertIn('blood_type_confirmed', response.context['form'].errors)
        response = self.client.post(url, {'sex': 'female', 'blood_type': 'A+',
                                          'blood_type_confirmed': 'on', 'allergies': 'Test allergy'})
        self.assertRedirects(response, url)
        profile = HealthProfile.objects.get(user=self.user)
        self.assertEqual(profile.blood_type, 'A+')
        self.assertTrue(profile.blood_type_confirmed)
        audit = AuditLog.objects.get(action='health_profile_update')
        self.assertNotIn('Test allergy', str(audit.metadata))


class DataIsolationWebTests(TestCase):
    def setUp(self):
        self.owner = make_user()
        self.other = make_user(email='other@example.test', first_name='Other')
        self.record = add(self.owner, Kind.WEIGHT, 80)
        self.client.force_login(self.other)

    def test_other_user_cannot_view_edit_delete_or_see_history(self):
        pk = self.record.pk
        for name in ('health:measurement_edit', 'health:measurement_delete', 'health:measurement_history'):
            self.assertEqual(self.client.get(reverse(name, args=[pk])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse('health:measurement_delete', args=[pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('health:measurement_edit', args=[pk]),
                                          {'value': '1', 'measured_at': local_input(ago())}).status_code, 404)
        self.record.refresh_from_db()
        self.assertEqual(self.record.value, Decimal('80'))

    def test_other_users_data_not_in_lists_or_overview(self):
        self.assertEqual(self.client.get(reverse('health:measurements')).context['page'].paginator.count, 0)
        overview = self.client.get(reverse('health:overview'))
        self.assertEqual(overview.context['total'], 0)
        self.assertContains(overview, 'Start tracking your health')

    def test_anonymous_redirected(self):
        self.client.logout()
        url = reverse('health:overview')
        self.assertRedirects(self.client.get(url), f"{reverse('accounts:login')}?next={url}")


class DashboardTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_empty_states(self):
        dash = self.client.get(reverse('core:dashboard'))
        self.assertContains(dash, 'No health measurements yet')
        overview = self.client.get(reverse('health:overview'))
        self.assertContains(overview, 'Start tracking your health')
        self.assertContains(overview, 'not replace a consultation')

    def test_dashboard_shows_latest_real_values(self):
        add(self.user, Kind.WEIGHT, 70.0, when=ago(days=3))
        add(self.user, Kind.WEIGHT, 71.2, when=ago(days=1))
        add(self.user, Kind.BLOOD_PRESSURE, 118, 76)
        dash = self.client.get(reverse('core:dashboard'))
        self.assertContains(dash, '71.2')
        self.assertContains(dash, '118/76')
        tiles = {kind: m for kind, _, m in dash.context['health_tiles']}
        self.assertIsNone(tiles['pulse'])  # no invented pulse value

    def test_overview_never_labels_values(self):
        add(self.user, Kind.BLOOD_PRESSURE, 185, 115)
        page = self.client.get(reverse('health:overview')).content.decode().lower()
        for word in ('normal', 'abnormal', 'dangerous', 'high blood pressure', 'hypertension'):
            self.assertNotIn(word, page)


class StatisticsTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_period_stats_and_series(self):
        add(self.user, Kind.WEIGHT, 80, when=ago(days=60))
        add(self.user, Kind.WEIGHT, 78, when=ago(days=20))
        add(self.user, Kind.WEIGHT, 77, when=ago(days=3))
        add(self.user, Kind.BLOOD_PRESSURE, 120, 80, when=ago(days=5))
        add(self.user, Kind.BLOOD_PRESSURE, 130, 84, when=ago(days=2))

        stats = {s['kind']: s for s in services.period_stats(self.user, '30')}
        self.assertEqual(stats['weight']['count'], 2)
        self.assertEqual(stats['weight']['min'], 77.0)
        self.assertEqual(stats['weight']['max'], 78.0)
        self.assertEqual(stats['weight']['change'], -1.0)
        self.assertEqual(stats['blood_pressure']['avg2'], 82.0)
        self.assertEqual(stats['blood_pressure']['change2'], 4)

        all_time = {s['kind']: s for s in services.period_stats(self.user, 'all')}
        self.assertEqual(all_time['weight']['count'], 3)
        week = {s['kind']: s for s in services.period_stats(self.user, '7')}
        self.assertEqual(week['weight']['count'], 1)

        series = services.chart_series(self.user, '90')
        weights = [p['v'] for p in series['weight']['points']]
        self.assertEqual(weights, [80.0, 78.0, 77.0])  # oldest first
        self.assertEqual(series['blood_pressure']['points'][0]['v2'], 80.0)
        self.assertEqual(series['sleep']['points'], [])

    def test_unknown_period_falls_back_to_default(self):
        self.assertEqual(services.normalize_period('365'), services.DEFAULT_PERIOD)


class HealthAPITests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.other = make_user(email='other@example.test')
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.list_url = reverse('health_api:measurement-list')

    def test_all_endpoints_require_authentication(self):
        anon = APIClient()
        m = add(self.user, Kind.PULSE, 60)
        urls = [self.list_url, reverse('health_api:measurement-detail', args=[m.pk]),
                reverse('health_api:measurement-history', args=[m.pk]),
                reverse('health_api:history'), reverse('health_api:stats'),
                reverse('health_api:profile')]
        for url in urls:
            self.assertIn(anon.get(url).status_code, (401, 403), url)
        self.assertIn(anon.post(self.list_url, {}, format='json').status_code, (401, 403))

    def test_create_list_update_delete(self):
        response = self.api.post(self.list_url, {
            'kind': 'blood_pressure', 'value': 122, 'value2': 81,
            'measured_at': ago(hours=1).isoformat(), 'comment': 'morning'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body['unit'], 'mmHg')
        self.assertEqual(body['display_value'], '122/81')
        pk = body['id']

        response = self.api.patch(reverse('health_api:measurement-detail', args=[pk]),
                                  {'value2': 79}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['value2'], 79)

        history = self.api.get(reverse('health_api:measurement-history', args=[pk])).json()
        self.assertEqual([h['action'] for h in history], ['updated', 'created'])

        self.assertEqual(self.api.delete(reverse('health_api:measurement-detail', args=[pk])).status_code, 204)
        history = self.api.get(reverse('health_api:history'), {'measurement': pk}).json()['results']
        self.assertEqual(history[0]['action'], 'deleted')
        self.assertFalse(history[0]['exists'])

    def test_api_validation(self):
        bad = [
            {'kind': 'weight', 'value': 900, 'measured_at': ago().isoformat()},
            {'kind': 'blood_pressure', 'value': 120, 'measured_at': ago().isoformat()},
            {'kind': 'pulse', 'value': 60, 'measured_at': (timezone.now() + datetime.timedelta(days=2)).isoformat()},
            {'kind': 'unknown', 'value': 1, 'measured_at': ago().isoformat()},
        ]
        for data in bad:
            self.assertEqual(self.api.post(self.list_url, data, format='json').status_code, 400, data)
        m = add(self.user, Kind.WEIGHT, 70)
        response = self.api.patch(reverse('health_api:measurement-detail', args=[m.pk]),
                                  {'kind': 'pulse'}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_list_filters(self):
        add(self.user, Kind.WEIGHT, 70, when=ago(days=1))
        add(self.user, Kind.WEIGHT, 71, when=ago(days=45))
        add(self.user, Kind.PULSE, 60, when=ago(days=2))
        def count(**params):
            return self.api.get(self.list_url, params).json()['count']
        self.assertEqual(count(), 3)
        self.assertEqual(count(kind='weight'), 2)
        self.assertEqual(count(period='30'), 2)
        self.assertEqual(count(kind='weight', period='all'), 2)
        day = timezone.localdate(ago(days=45))
        self.assertEqual(count(**{'from': day.isoformat(), 'to': day.isoformat()}), 1)
        self.assertEqual(self.api.get(self.list_url, {'period': '12'}).status_code, 400)
        self.assertEqual(self.api.get(self.list_url, {'from': 'yesterday'}).status_code, 400)

    def test_isolation_between_users(self):
        theirs = add(self.other, Kind.WEIGHT, 90)
        mine = add(self.user, Kind.WEIGHT, 70)
        results = self.api.get(self.list_url).json()['results']
        self.assertEqual([r['id'] for r in results], [mine.pk])
        detail = reverse('health_api:measurement-detail', args=[theirs.pk])
        self.assertEqual(self.api.get(detail).status_code, 404)
        self.assertEqual(self.api.patch(detail, {'value': 1}, format='json').status_code, 404)
        self.assertEqual(self.api.delete(detail).status_code, 404)
        self.assertEqual(self.api.get(reverse('health_api:measurement-history', args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.api.get(reverse('health_api:history'), {'measurement': theirs.pk}).json()['count'], 0)
        stats = self.api.get(reverse('health_api:stats'), {'period': 'all'}).json()
        self.assertEqual(stats['total_measurements'], 1)
        self.assertEqual(stats['latest']['weight']['value'], 70.0)
        theirs.refresh_from_db()
        self.assertEqual(theirs.value, Decimal('90'))

    def test_owner_cannot_be_reassigned(self):
        response = self.api.post(self.list_url, {
            'kind': 'pulse', 'value': 60, 'measured_at': ago().isoformat(),
            'user': self.other.pk}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Measurement.objects.get(pk=response.json()['id']).user, self.user)

    def test_profile_endpoint(self):
        url = reverse('health_api:profile')
        self.assertEqual(self.api.get(url).json()['blood_type'], '')
        response = self.api.patch(url, {'blood_type_confirmed': True}, format='json')
        self.assertEqual(response.status_code, 400)
        response = self.api.patch(url, {'blood_type': 'O-', 'blood_type_confirmed': True}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(HealthProfile.objects.get(user=self.user).blood_type, 'O-')
        self.assertFalse(HealthProfile.objects.filter(user=self.other, blood_type='O-').exists())
        self.assertEqual(self.api.put(url, {}, format='json').status_code, 405)

    def test_stats_endpoint_empty_and_filled(self):
        url = reverse('health_api:stats')
        empty = self.api.get(url).json()
        self.assertEqual(empty['total_measurements'], 0)
        self.assertEqual(empty['latest'], {})
        self.assertEqual(empty['stats'], [])
        add(self.user, Kind.SLEEP, 7.5, when=ago(days=1))
        filled = self.api.get(url, {'period': '7'}).json()
        self.assertEqual(filled['latest']['sleep']['display'], '7.5')
        self.assertEqual(filled['series']['sleep']['points'][0]['v'], 7.5)
        self.assertEqual(self.api.get(url, {'period': 'year'}).status_code, 400)

    def test_session_write_requires_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        client.login(email='anna@example.test', password=PASSWORD)
        response = client.post(self.list_url, {'kind': 'pulse', 'value': 60,
                                               'measured_at': ago().isoformat()}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Measurement.objects.exists())


class NoSpuriousChangeTests(TestCase):
    def test_resaving_same_value_records_no_change(self):
        user = make_user()
        m = add(user, Kind.WEIGHT, 72.5)
        fresh = Measurement.objects.get(pk=m.pk)  # value now '72.50' from the DB
        _, changed = services.update_measurement(fresh, value=Decimal('72.5'))
        self.assertEqual(changed, [])
        self.assertEqual(MeasurementRevision.objects.filter(measurement_ref=m.pk).count(), 1)
