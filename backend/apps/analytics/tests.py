"""Stage 13 — Health Reports & Analytics (+ notification preview privacy).
Synthetic data only; no network; PDFs are generated in memory."""

import csv
import datetime
import io
from decimal import Decimal
from io import StringIO
from unittest import mock

import pypdfium2 as pdfium
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import City
from apps.core.models import AuditLog
from apps.doctors import services as doctors
from apps.doctors.models import Doctor
from apps.doctors.sources import demo as demo_providers
from apps.doctors.tests import make_clinic, make_doctor, slot_at
from apps.family import services as family
from apps.family.tests import add_child, share
from apps.health.models import HealthProfile, Measurement
from apps.medicines.models import Medication
from apps.notifications import services as notification_services
from apps.prescriptions.models import Prescription, PrescriptionItem
from apps.reminders.models import DoseEvent, Notification as Legacy
from apps.reminders.tests import add_time, at, make_med
from apps.reports.models import LabReport, LabResult
from apps.reports.tests import make_report

from . import csv_export, pdf, period as periods, report, services

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
UTC = datetime.timezone.utc


def make_user(email, tz='UTC', city=None):
    return User.objects.create_user(email=email, password=PASSWORD, first_name=email.split('@')[0].title(),
                                    last_name='Synthetic', timezone=tz, city=city,
                                    country=city.country if city else None)


def bp(user, sys_, dia, when):
    return Measurement.objects.create(user=user, kind='blood_pressure', value=Decimal(sys_), value2=Decimal(dia),
                                      measured_at=when)


def pulse(user, value, when):
    return Measurement.objects.create(user=user, kind='pulse', value=Decimal(value), measured_at=when)


def dose(user, med, when, status='pending'):
    return DoseEvent.objects.create(user=user, medication=med, local_date=when.date(), scheduled_for=when,
                                    dose_amount=Decimal('1'), status=status,
                                    recorded_at=when if status != 'pending' else None)


def custom(start, end):
    return {'period': 'custom', 'start': start, 'end': end}


def pdf_text(content):
    doc = pdfium.PdfDocument(content)
    try:
        return '\n'.join(doc[i].get_textpage().get_text_range() for i in range(len(doc))), len(doc), doc[0].get_size()
    finally:
        doc.close()


class Base(TestCase):
    def setUp(self):
        self.user = make_user('owner@example.test')
        self.other = make_user('stranger@example.test')
        self.client.force_login(self.user)

    def api(self, user=None):
        client = APIClient()
        client.force_login(user or self.user)
        return client

    def period(self, start='2026-11-01', end='2026-11-30', user=None):
        return periods.parse(custom(start, end), user or self.user)


# ====================================================================== periods

class PeriodTests(Base):
    def test_presets_and_custom(self):
        now = at(2026, 11, 30, 12, 0)
        p = periods.parse({'period': '7d'}, self.user, now)
        self.assertEqual((p.start, p.end, p.days), (datetime.date(2026, 11, 24), datetime.date(2026, 11, 30), 7))
        self.assertEqual(periods.parse({'period': '12m'}, self.user, now).days, 365)
        self.assertEqual(periods.parse({}, self.user, now).key, '30d')
        p = periods.parse(custom('2026-10-01', '2026-10-31'), self.user, now)
        self.assertEqual(p.previous().end, datetime.date(2026, 9, 30))
        self.assertEqual(p.previous().days, 31)

    def test_invalid_ranges(self):
        now = at(2026, 11, 30, 12, 0)
        for params in ({'period': 'forever'}, custom('2026-11-10', '2026-11-01'), custom('2026-11-01', '2027-01-01'),
                       custom('2026-02-30', '2026-03-01'), custom('x', 'y'), {'period': 'custom'},
                       custom('2020-01-01', '2026-11-01')):
            with self.assertRaises(periods.PeriodError, msg=params):
                periods.parse(params, self.user, now)
        r = self.api().get('/api/v1/analytics/blood-pressure/', custom('2026-11-10', '2026-11-01'))
        self.assertEqual(r.status_code, 400)
        page = self.client.get(reverse('analytics:blood_pressure'), custom('2026-11-10', '2026-11-01'))
        self.assertContains(page, 'Showing the last 30 days instead')

    def test_day_boundaries_use_profile_timezone(self):
        user = make_user('tz@example.test', tz='Asia/Dushanbe')
        bp(user, 120, 80, datetime.datetime(2026, 11, 10, 23, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=5))))
        bp(user, 130, 85, datetime.datetime(2026, 11, 11, 0, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=5))))
        self.assertEqual(services.blood_pressure(user, self.period('2026-11-10', '2026-11-10', user))['count'], 1)
        self.assertEqual(services.blood_pressure(user, self.period('2026-11-11', '2026-11-11', user))['count'], 1)


# ====================================================================== blood pressure

class BloodPressureTests(Base):
    def test_statistics(self):
        for d, (s, di) in enumerate([(120, 80), (130, 85), (141, 92)], start=1):
            bp(self.user, s, di, at(2026, 11, d, 8, 0))
        pulse(self.user, 70, at(2026, 11, 2, 8, 0))
        pulse(self.user, 81, at(2026, 11, 3, 8, 0))
        bp(self.user, 200, 120, at(2026, 10, 20, 8, 0))          # previous period
        bp(self.other, 90, 60, at(2026, 11, 2, 8, 0))             # another account
        data = services.blood_pressure(self.user, self.period())
        self.assertEqual(data['count'], 3)
        self.assertEqual(data['systolic'], {'avg': 130.3, 'min': 120.0, 'max': 141.0, 'change_vs_previous': -69.7})
        self.assertEqual((data['diastolic']['avg'], data['diastolic']['min'], data['diastolic']['max']), (85.7, 80.0, 92.0))
        self.assertEqual((data['pulse']['count'], data['pulse']['avg']), (2, 75.5))
        self.assertEqual([r['systolic'] for r in data['readings']], [120, 130, 141])
        payload = services.bp_chart_payload(data, self.user)
        self.assertEqual(len(payload['series']['systolic']['points']), 3)   # recorded points only

    def test_empty(self):
        data = services.blood_pressure(self.user, self.period())
        self.assertEqual(data['count'], 0)
        self.assertIsNone(data['systolic']['avg'])
        self.assertIsNone(data['systolic']['change_vs_previous'])
        page = self.client.get(reverse('analytics:blood_pressure'), custom('2026-11-01', '2026-11-30'))
        self.assertContains(page, 'No readings in this period')

    def test_page_and_api(self):
        bp(self.user, 120, 80, at(2026, 11, 5, 8, 0))
        page = self.client.get(reverse('analytics:blood_pressure'), custom('2026-11-01', '2026-11-30'))
        self.assertContains(page, 'Calculated statistics')
        self.assertContains(page, 'data-chart="systolic"')
        data = self.api().get('/api/v1/analytics/blood-pressure/', custom('2026-11-01', '2026-11-30')).json()
        self.assertEqual(data['count'], 1)
        self.assertNotIn('risk', str(data).lower())


# ====================================================================== medication adherence

class AdherenceTests(Base):
    def setUp(self):
        super().setUp()
        self.med = make_med(self.user, name='Synthomycin')       # no schedule: ensure_doses adds nothing
        self.now = at(2026, 11, 20, 12, 0)

    def test_formula_and_classification(self):
        dose(self.user, self.med, at(2026, 11, 18, 9), 'taken')
        dose(self.user, self.med, at(2026, 11, 18, 21), 'taken')
        dose(self.user, self.med, at(2026, 11, 19, 9), 'skipped')
        dose(self.user, self.med, at(2026, 11, 19, 21))            # unrecorded
        dose(self.user, self.med, at(2026, 11, 20, 11))            # due now (within 2 h) → open
        dose(self.user, self.med, at(2026, 11, 20, 21))            # future → open
        data = services.medications(self.user, self.period(), self.now)
        t = data['totals']
        self.assertEqual((t['scheduled'], t['taken'], t['skipped'], t['unrecorded'], t['open'], t['completed']),
                         (6, 2, 1, 1, 2, 4))
        self.assertEqual(t['taken_share_pct'], 50.0)               # 2 / 4
        self.assertEqual(t['recorded_adherence_pct'], 66.7)        # 2 / 3
        self.assertEqual(data['per_medication'][0]['taken_share_pct'], 50.0)
        days = {str(b['bucket']): b for b in data['buckets']}
        self.assertEqual(days['2026-11-18']['taken_share_pct'], 100.0)
        self.assertIsNone(days['2026-11-20']['taken_share_pct'])   # only open doses → no %

    def test_zero_doses_and_future_only(self):
        self.assertIsNone(services.medications(self.user, self.period(), self.now)['totals']['taken_share_pct'])
        dose(self.user, self.med, at(2026, 11, 25, 9))
        t = services.medications(self.user, self.period(), self.now)['totals']
        self.assertEqual((t['scheduled'], t['open'], t['completed'], t['taken_share_pct']), (1, 1, 0, None))

    def test_weekly_and_monthly_buckets(self):
        for d in range(2, 16):
            dose(self.user, self.med, at(2026, 11, d, 9), 'taken' if d % 2 else 'skipped')
        weeks = services.medications(self.user, self.period(), self.now, buckets='week')['buckets']
        self.assertEqual(sum(w['scheduled'] for w in weeks), 14)
        months = services.medications(self.user, self.period(), self.now, buckets='month')['buckets']
        self.assertEqual(len(months), 1)
        self.assertEqual(months[0]['taken_share_pct'], 50.0)

    def test_never_changes_dose_records(self):
        d = dose(self.user, self.med, at(2026, 11, 19, 21))
        services.medications(self.user, self.period(), self.now)
        report.build(self.user, self.period(), ['intake', 'medications'], self.now)
        d.refresh_from_db()
        self.assertEqual(d.status, 'pending')
        self.assertFalse(DoseEvent.objects.exclude(status='pending').exists())

    def test_page_explains_formula(self):
        dose(self.user, self.med, at(2026, 11, 18, 9), 'taken')
        page = self.client.get(reverse('analytics:medications'), custom('2026-11-01', '2026-11-30'))
        self.assertContains(page, 'Taken share')
        self.assertContains(page, 'not counted as missed')
        self.assertContains(page, 'does not recommend dose changes')


# ====================================================================== labs

class LabTests(Base):
    def test_confirmed_only_units_and_ranges(self):
        make_report(self.user, [('Glucose', '6.4', 'mmol/L', '3.9-5.8'), ('Ferritin', '40', 'ng/mL', '')],
                    day=datetime.date(2026, 11, 5))
        make_report(self.user, [('Glucose', '110', 'mg/dL', '70-100')], day=datetime.date(2026, 11, 10))
        make_report(self.user, [('Sodium', '140', 'mmol/L', '135-145')], status=LabReport.Status.DRAFT,
                    day=datetime.date(2026, 11, 12))
        unchecked = make_report(self.user, [('Potassium', '4.0', 'mmol/L', '3.5-5.0')], day=datetime.date(2026, 11, 12))
        LabResult.objects.filter(report=unchecked).update(verified=False)
        data = services.labs(self.user, self.period())
        names = {(a['name'], a['unit']) for a in data['analytes']}
        self.assertIn(('Glucose', 'mmol/L'), names)
        self.assertIn(('Glucose', 'mg/dL'), names)                # different units never merged
        self.assertNotIn('Sodium', {n for n, _ in names})          # draft excluded
        self.assertNotIn('Potassium', {n for n, _ in names})       # unchecked result excluded
        ferritin = next(a for a in data['analytes'] if a['name'] == 'Ferritin')
        self.assertEqual((ferritin['unknown'], ferritin['within'], ferritin['above']), (1, 0, 0))
        self.assertEqual(data['drafts_not_counted'], 1)
        glucose = next(a for a in data['analytes'] if a['unit'] == 'mmol/L')
        detail = services.labs(self.user, self.period(), glucose['id'])['analyte']
        self.assertEqual([p['unit'] for p in detail['points']], ['mmol/L'])

    def test_foreign_analyte_is_404(self):
        make_report(self.other, [('Glucose', '6.4', 'mmol/L', '3.9-5.8')], day=datetime.date(2026, 11, 5))
        foreign = self.other.lab_analytes.first() if hasattr(self.other, 'lab_analytes') else None
        from apps.reports.models import LabAnalyte
        foreign = LabAnalyte.objects.get(user=self.other)
        self.assertEqual(self.client.get(reverse('analytics:labs'), {'analyte': foreign.pk}).status_code, 404)
        self.assertEqual(self.api().get('/api/v1/analytics/labs/', {'analyte': foreign.pk}).status_code, 404)
        self.assertEqual(self.api().get('/api/v1/analytics/labs/', {'analyte': 'x'}).status_code, 400)

    def test_lab_page_and_no_ai_text(self):
        make_report(self.user, [('Glucose', '6.4', 'mmol/L', '3.9-5.8')], day=datetime.date(2026, 11, 5))
        page = self.client.get(reverse('analytics:labs'), custom('2026-11-01', '2026-11-30'))
        self.assertContains(page, 'never converted')
        self.assertNotContains(page, 'AI-generated')                 # Lab analytics never show AI text
        self.assertNotContains(page, 'amoxicillin')


# ====================================================================== prescriptions & appointments

class PrescriptionAppointmentTests(Base):
    def test_prescription_statistics(self):
        rx = Prescription.objects.create(user=self.user, status='confirmed', confirmed_at=timezone.now())
        item = PrescriptionItem.objects.create(prescription=rx, medicine_name='Checkamol', verified=True)
        Prescription.objects.create(user=self.user)                                  # draft
        Medication.objects.create(user=self.user, name='Checkamol', unit='tablet', start_date=datetime.date(2026, 11, 1),
                                  source='prescription', source_item=item)
        data = services.prescriptions(self.user, periods.parse({'period': '30d'}, self.user))
        self.assertEqual((data['confirmed_count'], data['awaiting_review']), (1, 1))
        self.assertEqual(data['history'][0]['linked_medications'], 1)
        self.assertEqual(data['schedules']['from_prescriptions'], 1)

    def test_appointments_and_demo_labelling(self):
        city = City.objects.select_related('country').get(name='Dushanbe')
        provider = make_user('provider@example.test', city=city)
        doctor = make_doctor(make_clinic(city), user=provider)
        a = doctors.request_appointment(self.user, self.user, doctor, slot_at(doctor, days=2))
        doctors.change_status(a, 'confirmed', provider, 'provider')
        doctors.change_status(a, 'completed', provider, 'provider', now=a.ends_at)
        demo_providers.load_city(city)
        from apps.doctors import scheduling
        d = Doctor.objects.filter(source__code='demo-providers', accepts_appointments=True).first()
        doctors.request_appointment(self.user, self.user, d, scheduling.day_slots(d, slot_at(d, days=2, weekday_only=True).date())[0].starts_at)
        p = periods.parse(custom(timezone.now().date().isoformat(),
                                 timezone.now().date().isoformat()), self.user)
        p.end = p.end + datetime.timedelta(days=5)
        data = services.appointments(self.user, p)
        self.assertEqual((data['counts']['completed'], data['counts']['requested'], data['counts']['simulated']), (1, 0, 1))
        self.assertEqual(data['specialties_visited'], [('Cardiologist', 1)])
        self.assertTrue(any(h['demo'] for h in data['history']))
        built = report.build(self.user, p, ['appointments'])
        self.assertTrue(built['has_demo'])
        content = pdf.render(built)
        text, _, _ = pdf_text(content)
        self.assertIn('DEMO (simulated)', text)
        self.assertIn('NOT real medical visits', text)


# ====================================================================== report, PDF, CSV

class ReportTests(Base):
    def setUp(self):
        super().setUp()
        self.user.first_name, self.user.last_name = 'Тест', 'Ҳамроҳ'
        self.user.birth_date = datetime.date(1990, 5, 1)
        self.user.save()
        HealthProfile.objects.update_or_create(user=self.user, defaults={'allergies': 'Пенициллин; қаҳва', 'blood_type': 'A+'})
        bp(self.user, 125, 82, at(2026, 11, 5, 8, 0))
        med = make_med(self.user, name='Парацетамол <b>&</b> ҷӯғ')
        dose(self.user, med, at(2026, 11, 6, 9), 'taken')
        make_report(self.user, [('Глюкоза', '6,4', 'ммоль/л', '3,9-5,8')], day=datetime.date(2026, 11, 7))

    def test_sections_and_profile_info_opt_in(self):
        self.assertEqual(report.parse_sections({}), report.DEFAULT_SECTIONS)
        with self.assertRaises(report.ReportError):
            report.parse_sections({'sections': 'blood_pressure,everything'})
        data = report.build(self.user, self.period(), ['blood_pressure'])
        self.assertNotIn('profile', data)
        with self.assertRaises(report.ReportError):
            report.build(self.user, self.period(), [])
        data = report.build(self.user, self.period(), ['profile', 'labs'])
        self.assertEqual(data['profile']['blood_type'], 'A+')
        self.assertEqual(self.api().get('/api/v1/analytics/report/preview/', {'sections': 'nope'}).status_code, 400)

    def test_preview_page(self):
        page = self.client.get(reverse('analytics:report'), {**custom('2026-11-01', '2026-11-30'), 'submitted': '1',
                                                             'sections': ['blood_pressure', 'intake', 'labs']})
        self.assertContains(page, 'not an official medical certificate')
        self.assertContains(page, 'Глюкоза')
        self.assertContains(page, 'Парацетамол &lt;b&gt;&amp;&lt;/b&gt; ҷӯғ')
        self.assertNotContains(page, 'Пенициллин')                    # profile info not selected
        self.assertContains(page, 'Yes, download PDF')

    def test_pdf_unicode_layout_and_escaping(self):
        data = report.build(self.user, self.period(), report.SECTION_KEYS)
        content = pdf.render(data)
        self.assertTrue(content.startswith(b'%PDF'))
        text, pages, size = pdf_text(content)
        for expected in ('MY HEALTH', 'Тест Ҳамроҳ', 'Глюкоза', 'ммоль/л', 'Пенициллин; қаҳва', 'Парацетамол <b>&</b> ҷӯғ',
                         'Page 1 of', 'not an official medical certificate'.upper()[:3]):
            self.assertIn(expected, text, expected)
        self.assertIn('NOT an official medical certificate', text)
        self.assertAlmostEqual(size[0], 595.3, delta=1)              # A4 portrait
        self.assertAlmostEqual(size[1], 841.9, delta=1)
        self.assertNotIn(b'/URI', content)                           # no external links/resources

    def test_pdf_download_headers_and_audit(self):
        r = self.client.get(reverse('analytics:report_pdf'), {**custom('2026-11-01', '2026-11-30'),
                                                              'sections': ['blood_pressure', 'labs']})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertIn('no-store', r['Cache-Control'])
        self.assertIn('private', r['Cache-Control'])
        log = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
        self.assertEqual(log.metadata['format'], 'pdf')
        self.assertNotIn('Глюкоза', str(log.metadata))
        api = self.api().get('/api/v1/analytics/report/pdf/', {'period': '12m', 'sections': 'labs'})
        self.assertEqual(api.status_code, 200)
        self.assertTrue(api.content.startswith(b'%PDF'))

    def test_large_report_paginates(self):
        for i in range(120):
            bp(self.user, 120 + i % 10, 80, at(2026, 11, 1 + i % 28, 6 + i % 12, 0))
        _, pages, _ = pdf_text(pdf.render(report.build(self.user, self.period(), ['blood_pressure'])))
        self.assertGreater(pages, 1)

    def test_missing_font_is_a_clear_error(self):
        with mock.patch.object(pdf, '_FONTS', {}), mock.patch.object(pdf, '_find', return_value=None):
            with self.assertRaises(pdf.FontUnavailable):
                pdf.render(report.build(self.user, self.period(), ['blood_pressure']))

    def test_csv_exports(self):
        Measurement.objects.filter(user=self.user).update(comment='=HYPERLINK("http://evil.example","x")')
        content, rows = csv_export.blood_pressure(self.user, self.period())
        self.assertTrue(content.startswith('﻿'.encode('utf-8')))
        parsed = list(csv.reader(io.StringIO(content.decode('utf-8-sig'))))
        self.assertEqual(parsed[0][:7], ['measured_at', 'timezone', 'type', 'systolic', 'diastolic', 'pulse', 'unit'])
        self.assertEqual(parsed[1][3:7], ['125', '82', '', 'mmHg'])
        self.assertTrue(parsed[1][7].startswith("'="))                # formula neutralised
        self.assertEqual(rows, 1)
        labs, _ = csv_export.labs(self.user, self.period())
        lab_rows = list(csv.reader(io.StringIO(labs.decode('utf-8-sig'))))
        self.assertEqual(lab_rows[1][1:5], ['Глюкоза', '6,4', 'ммоль/л', '3,9-5,8'])
        intake, _ = csv_export.intake(self.user, self.period())
        self.assertIn('Парацетамол', intake.decode('utf-8-sig'))
        for raw in (content, labs, intake):
            self.assertNotIn(b'owner@example.test', raw)
            self.assertNotIn('Тест'.encode(), raw)
        # Stage 16: plain numbers (e.g. a negative value "-1") stay numbers; formulas are neutralised.
        for value in ('-1+1', '-A1', '+x', '@x', '\tx', 'normal', '-1'):
            self.assertEqual(csv_export.safe(value), value if value in ('normal', '-1') else "'" + value)

    def test_csv_download(self):
        r = self.client.get(reverse('analytics:export_csv', args=['labs']), custom('2026-11-01', '2026-11-30'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('no-store', r['Cache-Control'])
        self.assertEqual(self.client.get('/app/analytics/export/passwords.csv').status_code, 404)
        self.assertEqual(self.api().get('/api/v1/analytics/export/intake/', {'period': '30d'}).status_code, 200)
        self.assertEqual(self.api().get('/api/v1/analytics/export/other/').status_code, 404)

    @override_settings(ANALYTICS_EXPORTS_PER_HOUR=2)
    def test_export_rate_limit(self):
        url = reverse('analytics:export_csv', args=['blood-pressure'])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse('analytics:report_pdf'), {'sections': ['labs']}).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 429)
        self.assertEqual(self.api().get('/api/v1/analytics/report/pdf/', {'sections': 'labs'}).status_code, 429)

    def test_safe_logging(self):
        with mock.patch('logging.Logger._log') as logged:
            pdf.render(report.build(self.user, self.period(), report.SECTION_KEYS))
            self.client.get(reverse('analytics:export_csv', args=['labs']), custom('2026-11-01', '2026-11-30'))
        self.assertNotIn('Глюкоза', str(logged.call_args_list))
        self.assertNotIn('Пенициллин', str(logged.call_args_list))


# ====================================================================== authorisation & family

class AuthorisationTests(Base):
    def setUp(self):
        super().setUp()
        self.child = add_child(self.user)
        self.kid = self.child.profile_user
        self.viewer = make_user('viewer@example.test')
        self.caregiver = make_user('caregiver@example.test')
        share(self.user, self.child, self.viewer, 'viewer')
        self.cg = share(self.user, self.child, self.caregiver, 'caregiver')
        bp(self.kid, 111, 71, timezone.now() - datetime.timedelta(days=1))
        bp(self.user, 155, 95, timezone.now() - datetime.timedelta(days=1))

    def hdr(self):
        return {'HTTP_X_PROFILE_ID': str(self.child.pk)}

    def test_registered_in_medical_namespaces(self):
        self.assertIn('analytics', family.MEDICAL_NAMESPACES)
        self.assertIn('analytics_api', family.MEDICAL_NAMESPACES)

    def test_profile_isolation(self):
        own = self.api().get('/api/v1/analytics/blood-pressure/').json()
        kid = self.api().get('/api/v1/analytics/blood-pressure/', **self.hdr()).json()
        self.assertEqual(own['systolic']['max'], 155.0)
        self.assertEqual(kid['systolic']['max'], 111.0)
        csv_kid = self.api().get('/api/v1/analytics/export/blood-pressure/', **self.hdr()).content.decode('utf-8-sig')
        self.assertIn('111', csv_kid)
        self.assertNotIn('155', csv_kid)

    def test_viewer_may_read_stranger_may_not(self):
        self.assertEqual(self.api(self.viewer).get('/api/v1/analytics/overview/', **self.hdr()).status_code, 200)
        for url in ('/api/v1/analytics/overview/', '/api/v1/analytics/export/blood-pressure/',
                    '/api/v1/analytics/report/pdf/'):
            self.assertEqual(self.api(self.other).get(url, **self.hdr()).status_code, 404, url)
        self.assertEqual(APIClient().get('/api/v1/analytics/overview/').status_code, 403)
        self.assertEqual(Client().get(reverse('analytics:dashboard')).status_code, 302)

    def test_revocation_is_immediate_for_exports(self):
        api = self.api(self.caregiver)
        # Stage 16: delegated roles need the separate export permission (explicitly granted here).
        self.assertEqual(api.get('/api/v1/analytics/export/blood-pressure/', **self.hdr()).status_code, 403)
        family.set_export_permission(self.user, self.cg, True)
        self.assertEqual(api.get('/api/v1/analytics/export/blood-pressure/', **self.hdr()).status_code, 200)
        family.revoke_access(self.user, self.cg)
        for url in ('/api/v1/analytics/export/blood-pressure/', '/api/v1/analytics/report/pdf/',
                    '/api/v1/analytics/overview/'):
            self.assertEqual(api.get(url, **self.hdr()).status_code, 404, url)
        client = Client()
        client.force_login(self.caregiver)
        session = client.session
        session['family_profile_id'] = self.child.pk
        session.save()
        r = client.get(reverse('analytics:report_pdf'))
        self.assertNotEqual(r.status_code, 200)

    def test_read_only_api_and_no_put(self):
        api = self.api()
        self.assertEqual(api.put('/api/v1/analytics/overview/', {}).status_code, 405)
        self.assertEqual(api.post('/api/v1/analytics/overview/', {}).status_code, 405)

    def test_csrf_on_family_profile_switch_remains(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        r = client.post(reverse('family:switch'), {'profile': self.child.pk, 'next': '/app/analytics/'})
        self.assertEqual(r.status_code, 403)

    def test_xss_in_names_is_escaped(self):
        med = make_med(self.user, name='<script>alert(1)</script>')
        dose(self.user, med, timezone.now() - datetime.timedelta(days=1), 'taken')
        page = self.client.get(reverse('analytics:medications')).content.decode()
        self.assertNotIn('<script>alert(1)</script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)

    def test_all_pages_render(self):
        for name in ('dashboard', 'blood_pressure', 'medications', 'labs', 'prescriptions', 'appointments', 'report'):
            self.assertEqual(self.client.get(reverse(f'analytics:{name}')).status_code, 200, name)
        for name in ('overview', 'blood-pressure', 'medications', 'labs', 'prescriptions', 'appointments'):
            self.assertEqual(self.api().get(f'/api/v1/analytics/{name}/').status_code, 200, name)


# ====================================================================== query efficiency

class QueryTests(Base):
    def _count(self, fn):
        with CaptureQueriesContext(connection) as ctx:
            fn()
        return len(ctx.captured_queries)

    def test_queries_do_not_grow_with_records(self):
        p = periods.parse({'period': '30d'}, self.user)

        def add(n, tag):
            for i in range(n):
                med = make_med(self.user, name=f'Med{tag}{i}')
                dose(self.user, med, timezone.now() - datetime.timedelta(days=1, hours=i), 'taken')
                make_report(self.user, [(f'Test{tag}{i}', '1', 'u', '0-2')], day=timezone.now().date())
        add(2, 'a')
        small = {k: self._count(lambda f=f: f(self.user, p)) for k, f in
                 (('meds', services.medications), ('labs', services.labs), ('appts', services.appointments))}
        add(8, 'b')
        large = {k: self._count(lambda f=f: f(self.user, p)) for k, f in
                 (('meds', services.medications), ('labs', services.labs), ('appts', services.appointments))}
        self.assertEqual(small, large)


# ====================================================================== notification preview privacy

class NotificationPrivacyTests(Base):
    def setUp(self):
        super().setUp()
        self.med = make_med(self.user, name='Secretomycin')
        add_time(self.med, 9)

    def poll(self):
        with mock.patch('django.utils.timezone.now', return_value=at(2026, 11, 20, 9, 5)):
            return self.api().get(reverse('reminders_api:notification-poll')).json()

    def test_browser_previews_are_generic_by_default(self):
        data = self.poll()
        self.assertEqual(data['preview'], 'generic')
        self.assertEqual(len(data['to_show']), 1)                      # reminders still work (regression)
        item = data['to_show'][0]
        self.assertEqual(item['title'], 'You have a medication reminder.')
        self.assertNotIn('Secretomycin', item['title'] + item['body'])
        self.assertEqual(Legacy.objects.get(kind='dose_due').title, 'Time for Secretomycin 10 mg')  # in-app unchanged

    def test_opt_in_shows_details(self):
        prefs = notification_services.get_settings(self.user)
        prefs.show_details_in_external = True
        prefs.save()
        data = self.poll()
        self.assertEqual(data['preview'], 'detailed')
        self.assertIn('Secretomycin', data['to_show'][0]['title'])

    def test_center_external_previews_stay_generic(self):
        from apps.notifications import producers
        producers.medication(self.user, at(2026, 11, 20, 9, 5))
        for n in self.user.center_notifications.all():
            self.assertNotIn('Secretomycin', n.preview_title + n.preview_body)

    def test_settings_page_explains_opt_in(self):
        page = self.client.get(reverse('notifications:settings'))
        self.assertContains(page, 'browser pop-ups')
        self.assertContains(page, 'You have a medication reminder.')


class MigrationTests(TestCase):
    def test_migrations_consistent(self):
        out = StringIO()
        call_command('makemigrations', '--check', '--dry-run', stdout=out, stderr=out)
        self.assertIn('No changes detected', out.getvalue())


class LayoutRegressionTests(Base):
    """Stage 12 left a stray </div> in app_base.html that closed .app__main
    early (content dropped below the first screen on desktop)."""

    def test_content_is_inside_main_column(self):
        from html.parser import HTMLParser

        class Stack(HTMLParser):
            VOID = {'img', 'input', 'br', 'meta', 'link', 'hr', 'source', 'path', 'circle', 'rect', 'line'}

            def __init__(self):
                super().__init__()
                self.stack, self.parent_of_content = [], None

            def handle_starttag(self, tag, attrs):
                cls = dict(attrs).get('class') or ''
                if 'app__content' in cls.split():
                    self.parent_of_content = self.stack[-1] if self.stack else None
                if tag not in self.VOID:
                    self.stack.append(cls)

            def handle_endtag(self, tag):
                if tag not in self.VOID and self.stack:
                    self.stack.pop()

        for url in (reverse('core:dashboard'), reverse('analytics:dashboard'), reverse('notifications:list')):
            parser = Stack()
            parser.feed(self.client.get(url).content.decode())
            self.assertEqual(parser.parent_of_content, 'app__main', url)
