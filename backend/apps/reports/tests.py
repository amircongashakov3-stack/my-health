"""Stage 7 — Lab reports. Synthetic data only; no network (AI HTTP is mocked in-process)."""

import atexit
import unittest
import datetime
import json
import shutil
import tempfile
from decimal import Decimal
from unittest import mock

import httpx2
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.ai_assistant.services import lab_ai, lab_catalog, ocr
from apps.core.models import AuditLog
from apps.prescriptions.tests import make_user, pdf_bytes, png_bytes
from apps.prescriptions.tests_audit import AI_ON, FAKE_KEY, text_pdf

from . import services
from .models import LabAnalyte, LabDocument, LabExplanation, LabReport, LabResult
from .parser import compare, parse_lines, parse_range, parse_value

TMP_PRIVATE = tempfile.mkdtemp(prefix='myhealth-lab-private-')
atexit.register(shutil.rmtree, TMP_PRIVATE, True)

OCR_ON = {'available': True, 'images': True, 'engine': 'test', 'label': 'Test', 'languages': [],
          'pdf_text_layer': True, 'message': 'test'}


def line(text, conf=0.99, x=None, y=None, w=0.1, h=0.02):
    return ocr.OCRLine(text, conf, x=x, y=y, w=w if x is not None else None, h=h if x is not None else None)


def table_lines():
    """A synthetic table as an OCR engine returns it: separate cells with boxes.
    The value of Ferritin is missing (not read)."""
    rows = [('Test', 'Result', 'Units', 'Reference range'),
            ('Hemoglobin', '128', 'g/L', '120-160'),
            ('Glucose', '6.4', 'mmol/L', '3.9-5.8'),
            ('Ferritin', None, 'ng/mL', '15-150'),
            ('CRP', '<1', 'mg/L', '<5')]
    xs = (0.05, 0.40, 0.55, 0.70)
    out = []
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            if cell is not None:
                out.append(line(cell, x=xs[c], y=0.2 + r * 0.05))
    return out


def lab_upload(name='lab.png', content=None, content_type='image/png'):
    return SimpleUploadedFile(name, content if content is not None else png_bytes(), content_type=content_type)


def make_report(user, rows, status=LabReport.Status.CONFIRMED, day=None, lab='Synthetic Lab', group=True):
    """Synthetic report. ``group=True`` mimics the user's explicit choice
    after confirming: results without an existing confirmed grouping are added
    to the history as their own tests (Stage 7.2: nothing is grouped automatically)."""
    report = LabReport.objects.create(user=user, source=LabReport.Source.MANUAL, lab_name=lab,
                                      collected_on=day or datetime.date(2025, 1, 10))
    for i, (name, value, unit, rng) in enumerate(rows):
        LabResult.objects.create(report=report, position=i, name=name, value_text=value, unit=unit,
                                 range_text=rng, verified=True)
    if status == LabReport.Status.CONFIRMED:
        assert services.confirm(report) == []
        if group:
            for result in services.pending_grouping(user, report):
                services.track_as_new(user, result)
    return report


# ======================================================================
# Parser and flags — only the lab's own printed range is used
# ======================================================================

class ValueAndRangeTests(TestCase):
    def test_values(self):
        self.assertEqual(parse_value('6,4').number, Decimal('6.4'))
        v = parse_value('< 0.5')
        self.assertEqual((v.number, v.qualifier), (Decimal('0.5'), '<'))
        self.assertEqual(parse_value('≥10').qualifier, '>=')
        self.assertTrue(parse_value('Negative').qualitative)
        self.assertIsNone(parse_value('4.5 x 10^9').number)  # not guessed

    def test_ranges(self):
        r = parse_range('3.9 - 5.8')
        self.assertEqual((r.low, r.high), (Decimal('3.9'), Decimal('5.8')))
        r = parse_range('от 120 до 160')
        self.assertEqual((r.low, r.high), (Decimal('120'), Decimal('160')))
        r = parse_range('< 5')
        self.assertEqual((r.low, r.high, r.high_inclusive), (None, Decimal('5'), False))
        r = parse_range('>= 60')
        self.assertEqual((r.low, r.high, r.low_inclusive), (Decimal('60'), None, True))
        self.assertFalse(parse_range('see comment').known)
        self.assertFalse(parse_range('').known)

    def test_compare_uses_only_the_given_range(self):
        rng = parse_range('3.9-5.8')
        self.assertEqual(compare(parse_value('6.4'), rng), 'above')
        self.assertEqual(compare(parse_value('3.1'), rng), 'below')
        self.assertEqual(compare(parse_value('5.8'), rng), 'within')   # inclusive bound
        self.assertEqual(compare(parse_value('5'), parse_range('<5')), 'above')  # exclusive bound
        self.assertEqual(compare(parse_value('Negative'), rng), 'not_numeric')

    def test_no_universal_norms_when_range_missing(self):
        # Glucose 25 with no printed range: never flagged from "general" norms.
        self.assertEqual(compare(parse_value('25'), parse_range('')), 'unknown')
        report = make_report(make_user(), [('Glucose', '25', 'mmol/L', '')])
        self.assertEqual(report.results.get().flag, 'unknown')
        self.assertEqual(report.out_of_range_count, 0)

    def test_qualified_values_are_compared_safely(self):
        self.assertEqual(compare(parse_value('<1'), parse_range('<5')), 'within')
        self.assertEqual(compare(parse_value('>200'), parse_range('10-150')), 'above')
        # "<10" against 5-15 could be either side: unknown, not guessed.
        self.assertEqual(compare(parse_value('<10'), parse_range('5-15')), 'unknown')


class TableParsingTests(TestCase):
    def test_rows_and_columns_from_cell_boxes(self):
        parsed = parse_lines(table_lines())
        by_name = {r.name: r for r in parsed.results}
        self.assertEqual(set(by_name), {'Hemoglobin', 'Glucose', 'Ferritin', 'CRP'})
        self.assertEqual((by_name['Glucose'].value.text, by_name['Glucose'].unit, by_name['Glucose'].range.text),
                         ('6.4', 'mmol/L', '3.9-5.8'))
        # Missing value stays empty — the range is NOT shifted into the result column.
        self.assertEqual(by_name['Ferritin'].value.text, '')
        self.assertEqual(by_name['Ferritin'].range.text, '15-150')
        self.assertTrue(any('could not be read' in i for i in by_name['Ferritin'].issues))
        self.assertEqual(by_name['CRP'].value.qualifier, '<')

    def test_text_lines_without_boxes(self):
        lines = [line('Collected: 12.03.2025'), line('Hemoglobin  128  g/L  120-160'),
                 line('Гемоглобин  130  г/л  120-160'), line('Glucose  6.4  mmol/L')]
        parsed = parse_lines(lines)
        self.assertEqual(parsed.collected_on, '2025-03-12')
        names = [r.name for r in parsed.results]
        self.assertIn('Гемоглобин', names)
        glucose = [r for r in parsed.results if r.name == 'Glucose'][0]
        self.assertEqual(glucose.range.text, '')
        self.assertTrue(any('No reference range' in i for i in glucose.issues))

    def test_low_confidence_row_is_left_empty(self):
        parsed = parse_lines([line('Hemoglobin  128  g/L  120-160', conf=0.3)])
        row = parsed.results[0]
        self.assertEqual((row.name, row.value.text), ('', ''))
        self.assertTrue(row.issues)

    def test_unit_with_digits_is_flagged(self):
        parsed = parse_lines([line('WBC  6.1  1019/L  4.0-9.0')])
        self.assertTrue(any('unit contains digits' in i for i in parsed.results[0].issues))

    def test_text_layer_pdf_is_read_with_layout(self):
        content = text_pdf(['Hemoglobin   128   g/L   120-160', 'Glucose   6.4   mmol/L   3.9-5.8'])
        result = ocr.recognise_document(content, 'application/pdf', layout=True)
        parsed = parse_lines(result.lines)
        self.assertEqual([r.name for r in parsed.results], ['Hemoglobin', 'Glucose'])


# ======================================================================
# Web workflow: upload → draft → manual review → user confirmation
# ======================================================================

@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class WorkflowTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def scan(self, method='local', **extra):
        with mock.patch.object(ocr, 'status', return_value=OCR_ON), \
                mock.patch.object(services.ocr, 'recognise_document',
                                  return_value=ocr.OCRResult(engine='test', lines=table_lines())):
            return self.client.post(reverse('reports:scan'),
                                    {'document': lab_upload(), 'method': method, **extra})

    def test_upload_creates_unconfirmed_draft_with_rows(self):
        response = self.scan()
        report = LabReport.objects.get(user=self.user)
        self.assertRedirects(response, reverse('reports:review', args=[report.pk]))
        self.assertEqual(report.status, 'draft')
        self.assertEqual(report.results.count(), 4)
        self.assertFalse(report.results.filter(verified=True).exists())
        self.assertIsNotNone(report.document)
        self.assertNotIn('/media/', report.document.file.name)
        # Unconfirmed → nowhere in trends, no analytes created.
        self.assertFalse(LabAnalyte.objects.exists())
        self.assertFalse(services.confirmed_results(self.user).exists())
        page = self.client.get(reverse('reports:review', args=[report.pk]))
        self.assertContains(page, 'Glucose')

    def test_confirm_requires_every_row_checked(self):
        self.scan()
        report = LabReport.objects.get()
        problems = services.confirm(report)
        self.assertTrue(problems)
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')

    def review_post(self, report, action='save', verified=True, value_override=None):
        data = {'rep-title': '', 'rep-lab_name': 'Synthetic Lab', 'rep-collected_on': '2025-02-01',
                'rep-notes': '', 'action': action}
        results = list(report.results.all())
        data.update({'items-TOTAL_FORMS': str(len(results)), 'items-INITIAL_FORMS': str(len(results)),
                     'items-MIN_NUM_FORMS': '0', 'items-MAX_NUM_FORMS': '200'})
        for i, r in enumerate(results):
            value = r.value_text or '20'
            if value_override and r.name in value_override:
                value = value_override[r.name]
            data.update({f'items-{i}-id': str(r.pk), f'items-{i}-name': r.name, f'items-{i}-value_text': value,
                         f'items-{i}-unit': r.unit, f'items-{i}-range_text': r.range_text})
            if verified:
                data[f'items-{i}-verified'] = 'on'
        return self.client.post(reverse('reports:review', args=[report.pk]), data)

    def test_review_and_confirm_then_trend_and_edit_back_to_draft(self):
        self.scan()
        report = LabReport.objects.get()
        response = self.review_post(report, action='confirm')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('reports:detail', args=[report.pk]) + '#history-grouping')
        report.refresh_from_db()
        self.assertEqual(report.status, 'confirmed')
        self.assertEqual(report.out_of_range_count, 1)  # Glucose above ITS lab range
        detail = self.client.get(reverse('reports:detail', args=[report.pk]))
        self.assertContains(detail, 'Above lab range')
        self.assertFalse(LabAnalyte.objects.exists())      # Stage 7.2: grouping is the user's choice
        self.assertContains(detail, 'Add to your test history')
        self.client.post(reverse('reports:group', args=[report.pk]), {'all': 'new'})
        glucose = LabAnalyte.objects.get(name='Glucose')
        self.assertEqual(self.client.get(reverse('reports:analyte', args=[glucose.pk])).status_code, 200)
        # Editing a confirmed report returns it to draft and removes it from trends.
        self.review_post(report, value_override={'Glucose': '5.0'})
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')
        self.assertFalse(services.confirmed_results(self.user).exists())
        self.assertEqual(self.client.get(reverse('reports:analyte', args=[glucose.pk])).status_code, 404)

    def test_unchecked_rows_block_confirmation(self):
        self.scan()
        report = LabReport.objects.get()
        self.review_post(report, action='confirm', verified=False)
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')

    def test_ai_method_needs_consent_and_connection(self):
        response = self.scan(method='ai')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(LabReport.objects.exists())
        with override_settings(**AI_ON):
            response = self.scan(method='ai')  # no consent ticked
            self.assertEqual(response.status_code, 200)
            self.assertFalse(LabReport.objects.exists())

    def test_document_only_and_private_file_serving(self):
        self.client.post(reverse('reports:scan'), {'document': lab_upload(), 'method': 'none'})
        report = LabReport.objects.get()
        self.assertEqual(report.results.count(), 0)
        response = self.client.get(reverse('reports:document', args=[report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')

    def test_pdf_page_preview(self):
        self.client.post(reverse('reports:scan'), {'document': lab_upload('l.pdf', pdf_bytes(2), 'application/pdf'),
                                                   'method': 'none'})
        report = LabReport.objects.get()
        self.assertEqual(report.document.pages, 2)
        response = self.client.get(reverse('reports:document_page', args=[report.pk, 2]))
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertEqual(self.client.get(reverse('reports:document_page', args=[report.pk, 3])).status_code, 404)

    def test_delete_document_keeps_results_and_removes_file(self):
        self.scan()
        report = LabReport.objects.get()
        storage, name = report.document.file.storage, report.document.file.name
        self.assertTrue(storage.exists(name))
        self.client.post(reverse('reports:document_delete', args=[report.pk]))
        report.refresh_from_db()
        self.assertIsNone(report.document)
        self.assertFalse(storage.exists(name))
        self.assertEqual(report.results.count(), 4)
        self.assertFalse(report.results.exclude(source_text='').exists())

    def test_delete_report_removes_file(self):
        self.scan()
        report = LabReport.objects.get()
        storage, name = report.document.file.storage, report.document.file.name
        self.client.post(reverse('reports:delete', args=[report.pk]))
        self.assertFalse(LabReport.objects.exists())
        self.assertFalse(LabDocument.objects.exists())
        self.assertFalse(storage.exists(name))

    def test_rejects_non_medical_file_types(self):
        response = self.client.post(reverse('reports:scan'), {
            'document': SimpleUploadedFile('x.html', b'<html>', content_type='text/html'), 'method': 'none'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(LabReport.objects.exists())

    def test_orphan_document_removed_if_report_creation_fails(self):
        from apps.prescriptions.validators import check_upload
        checked = check_upload(lab_upload())
        with mock.patch.object(LabReport.objects, 'create', side_effect=RuntimeError('db')):
            with self.assertRaises(RuntimeError):
                services.create_from_upload(self.user, checked, 'none')
        self.assertFalse(LabDocument.objects.exists())

    def test_audit_log_never_contains_values(self):
        self.scan()
        report = LabReport.objects.get()
        self.review_post(report, action='confirm')
        dumped = json.dumps(list(AuditLog.objects.values('metadata')), default=str)
        for secret in ('Glucose', '6.4', 'mmol', 'Hemoglobin'):
            self.assertNotIn(secret, dumped)

    def test_pages_render(self):
        make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')], day=datetime.date(2025, 1, 1))
        make_report(self.user, [('Glucose', '6.2', 'mmol/L', '3.9-5.8')], day=datetime.date(2025, 3, 1))
        for name in ('reports:list', 'reports:scan', 'reports:analytes', 'reports:compare', 'core:dashboard'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_future_collection_date_rejected(self):
        report = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')], status='draft')
        data = {'rep-lab_name': '', 'rep-title': '', 'rep-notes': '', 'action': 'save',
                'rep-collected_on': (timezone.localdate() + datetime.timedelta(days=3)).isoformat(),
                'items-TOTAL_FORMS': '0', 'items-INITIAL_FORMS': '0', 'items-MIN_NUM_FORMS': '0',
                'items-MAX_NUM_FORMS': '200'}
        response = self.client.post(reverse('reports:review', args=[report.pk]), data)
        self.assertEqual(response.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.collected_on, datetime.date(2025, 1, 10))


# ======================================================================
# Trends & comparison: confirmed only, same unit only
# ======================================================================

class TrendTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_series_contains_only_confirmed_and_verified(self):
        make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')], day=datetime.date(2025, 1, 1))
        make_report(self.user, [('Glucose', '9.9', 'mmol/L', '3.9-5.8')], status='draft',
                    day=datetime.date(2025, 2, 1))
        analyte = LabAnalyte.objects.get()
        points = services.series(self.user, analyte)
        self.assertEqual([p['value'] for p in points], [5.1])
        self.assertEqual(points[0]['range_low'], 3.9)

    def test_different_units_are_different_tests(self):
        make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')])
        make_report(self.user, [('Glucose', '92', 'mg/dL', '70-105')])
        self.assertEqual(LabAnalyte.objects.count(), 2)
        a, b = LabAnalyte.objects.order_by('unit')
        with self.assertRaises(ValueError):
            services.merge_analytes(self.user, a, b)

    def test_merge_same_unit(self):
        make_report(self.user, [('HGB', '130', 'g/L', '120-160')])
        make_report(self.user, [('Hemoglobin', '135', 'g/L', '120-160')], day=datetime.date(2025, 4, 1))
        source, target = LabAnalyte.objects.get(name='HGB'), LabAnalyte.objects.get(name='Hemoglobin')
        services.merge_analytes(self.user, source, target)
        self.assertEqual(len(services.series(self.user, target)), 2)
        log = AuditLog.objects.filter(action=AuditLog.Action.LAB_ANALYTE_MERGE).get()
        self.assertIsNotNone(log.metadata.get('source'))

    def test_compare_change_only_for_plain_numbers(self):
        first = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8'), ('CRP', '<1', 'mg/L', '<5')],
                            day=datetime.date(2025, 1, 1))
        second = make_report(self.user, [('Glucose', '6.0', 'mmol/L', '3.9-6.1'), ('CRP', '3', 'mg/L', '<5')],
                             day=datetime.date(2025, 5, 1))
        rows = {r['analyte'].name: r for r in services.compare_reports(self.user, first, second)}
        self.assertEqual(rows['Glucose']['change'], Decimal('0.9'))
        self.assertTrue(rows['Glucose']['range_differs'])
        self.assertIsNone(rows['CRP']['change'])

    def test_compare_page_ignores_drafts(self):
        first = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')])
        draft = make_report(self.user, [('Glucose', '6.1', 'mmol/L', '3.9-5.8')], status='draft')
        self.client.force_login(self.user)
        response = self.client.get(reverse('reports:compare'), {'a': first.pk, 'b': draft.pk})
        self.assertEqual(response.context['rows'], [])
        self.assertIsNone(response.context['second'])
        self.assertNotIn(draft, response.context['reports'])


# ======================================================================
# Isolation and CSRF
# ======================================================================

@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class IsolationTests(TestCase):
    def setUp(self):
        self.owner = make_user('owner@example.test')
        self.other = make_user('other@example.test')
        self.report = make_report(self.owner, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')])
        self.analyte = LabAnalyte.objects.get()

    def test_web_pages_404_for_other_user(self):
        self.client.force_login(self.other)
        for name, args in (('reports:detail', [self.report.pk]), ('reports:review', [self.report.pk]),
                           ('reports:document', [self.report.pk]), ('reports:analyte', [self.analyte.pk])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404, name)
        self.assertEqual(self.client.post(reverse('reports:delete', args=[self.report.pk])).status_code, 404)
        self.assertTrue(LabReport.objects.filter(pk=self.report.pk).exists())
        self.assertNotContains(self.client.get(reverse('reports:list')), 'Synthetic Lab')

    def test_api_404_for_other_user(self):
        api = APIClient()
        api.force_authenticate(self.other)
        self.assertEqual(api.get('/api/v1/lab-reports/').json()['results'], [])
        self.assertEqual(api.get(f'/api/v1/lab-reports/{self.report.pk}/').status_code, 404)
        self.assertEqual(api.delete(f'/api/v1/lab-reports/{self.report.pk}/').status_code, 404)
        self.assertEqual(api.get(f'/api/v1/analytes/{self.analyte.pk}/series/').status_code, 404)
        self.assertEqual(api.get('/api/v1/lab-results/').json(), [])
        self.assertEqual(api.get('/api/v1/lab-reports/compare/', {'a': self.report.pk, 'b': 999}).status_code, 404)

    def test_login_required(self):
        self.assertEqual(self.client.get(reverse('reports:list')).status_code, 302)
        self.assertIn(APIClient().get('/api/v1/lab-reports/').status_code, (401, 403))

    def test_csrf_enforced(self):
        client = self.client_class(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(reverse('reports:delete', args=[self.report.pk])).status_code, 403)
        api = APIClient(enforce_csrf_checks=True)
        api.force_login(self.owner)
        self.assertEqual(api.post('/api/v1/lab-reports/', {}, format='json').status_code, 403)


# ======================================================================
# REST API for Flutter
# ======================================================================

@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class APITests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_manual_create_edit_confirm(self):
        response = self.api.post('/api/v1/lab-reports/', {
            'lab_name': 'Synthetic Lab', 'collected_on': '2025-02-01',
            'results': [{'name': 'Glucose', 'value_text': '6.4', 'unit': 'mmol/L', 'range_text': '3.9-5.8'}]},
            format='json')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(data['status'], 'draft')
        self.assertEqual(data['results'][0]['flag'], 'above')
        self.assertTrue(data['confirmation_problems'])
        pk, rid = data['id'], data['results'][0]['id']
        response = self.api.post(f'/api/v1/lab-reports/{pk}/confirm/')
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()['problems'])
        self.api.patch(f'/api/v1/lab-reports/{pk}/', {'results': [{'id': rid, 'name': 'Glucose', 'value_text': '6.4',
                       'unit': 'mmol/L', 'range_text': '3.9-5.8', 'verified': True}]}, format='json')
        response = self.api.post(f'/api/v1/lab-reports/{pk}/confirm/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'confirmed')
        # Trends — after the user's explicit grouping (Stage 7.2)
        self.assertEqual(self.api.get('/api/v1/analytes/').json()['results'], [])
        pending = self.api.get('/api/v1/lab-results/pending-grouping/').json()
        self.assertEqual([p['name'] for p in pending], ['Glucose'])
        self.assertEqual(self.api.post(f"/api/v1/lab-results/{pending[0]['id']}/group/", {'new': True},
                                       format='json').status_code, 200)
        analytes = self.api.get('/api/v1/analytes/').json()['results']
        self.assertEqual(analytes[0]['results'], 1)
        series = self.api.get(f"/api/v1/analytes/{analytes[0]['id']}/series/").json()
        self.assertEqual(series['points'][0]['value'], 6.4)
        self.assertEqual(len(self.api.get('/api/v1/lab-results/', {'from': '2025-01-01'}).json()), 1)
        self.assertEqual(len(self.api.get('/api/v1/lab-results/', {'to': '2024-12-31'}).json()), 0)
        self.assertEqual(self.api.get('/api/v1/lab-results/', {'from': 'bad'}).status_code, 400)
        # Edit → back to draft → out of trends
        self.api.patch(f'/api/v1/lab-reports/{pk}/', {'notes': 'checked'}, format='json')
        self.assertEqual(self.api.get(f'/api/v1/lab-reports/{pk}/').json()['status'], 'draft')
        self.assertEqual(self.api.get('/api/v1/lab-results/').json(), [])
        self.assertEqual(self.api.get('/api/v1/analytes/').json()['results'], [])

    def test_patch_cannot_touch_other_reports_results(self):
        other = make_report(make_user('x@example.test'), [('Glucose', '5', 'mmol/L', '')], status='draft')
        mine = make_report(self.user, [('Glucose', '5', 'mmol/L', '')], status='draft')
        response = self.api.patch(f'/api/v1/lab-reports/{mine.pk}/', {'results': [
            {'id': other.results.get().pk, 'name': 'Hacked', 'value_text': '1'}]}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(other.results.get().name, 'Glucose')

    def test_put_not_allowed_and_read_only_status(self):
        report = make_report(self.user, [('Glucose', '5', 'mmol/L', '')], status='draft')
        self.assertEqual(self.api.put(f'/api/v1/lab-reports/{report.pk}/', {}, format='json').status_code, 405)
        self.api.patch(f'/api/v1/lab-reports/{report.pk}/', {'status': 'confirmed'}, format='json')
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')  # never confirmed except via /confirm/

    def test_scan_and_document(self):
        self.assertIn('methods', self.api.get('/api/v1/lab-reports/scanner/').json())
        with mock.patch.object(ocr, 'status', return_value=OCR_ON), \
                mock.patch.object(services.ocr, 'recognise_document',
                                  return_value=ocr.OCRResult(engine='test', lines=table_lines())):
            response = self.api.post('/api/v1/lab-reports/scan/', {'document': lab_upload(), 'method': 'local'},
                                     format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(data['status'], 'draft')
        self.assertEqual(len(data['results']), 4)
        self.assertFalse(any(r['verified'] for r in data['results']))
        pk = data['id']
        file_response = self.api.get(f'/api/v1/lab-reports/{pk}/document/')
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(self.api.delete(f'/api/v1/lab-reports/{pk}/document/').status_code, 204)
        self.assertEqual(self.api.get(f'/api/v1/lab-reports/{pk}/document/').status_code, 404)

    def test_scan_ai_refused_without_connection_or_consent(self):
        response = self.api.post('/api/v1/lab-reports/scan/', {'document': lab_upload(), 'method': 'ai'},
                                 format='multipart')
        self.assertEqual(response.status_code, 400)
        with override_settings(**AI_ON):
            response = self.api.post('/api/v1/lab-reports/scan/', {'document': lab_upload(), 'method': 'ai'},
                                     format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('ai_consent', response.json())
        self.assertFalse(LabReport.objects.exists())

    def test_compare_endpoint(self):
        a = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '3.9-5.8')], day=datetime.date(2025, 1, 1))
        b = make_report(self.user, [('Glucose', '6.0', 'mmol/L', '3.9-5.8')], day=datetime.date(2025, 2, 1))
        data = self.api.get('/api/v1/lab-reports/compare/', {'a': a.pk, 'b': b.pk}).json()
        self.assertAlmostEqual(data['rows'][0]['change'], 0.9)
        self.assertEqual(self.api.get('/api/v1/lab-reports/compare/', {'a': a.pk, 'b': a.pk}).status_code, 400)

    def test_merge_endpoint_same_unit_only(self):
        make_report(self.user, [('HGB', '130', 'g/L', '120-160')])
        make_report(self.user, [('Hemoglobin', '13', 'g/dL', '12-16')])
        hgb, hb = LabAnalyte.objects.get(name='HGB'), LabAnalyte.objects.get(name='Hemoglobin')
        response = self.api.post(f'/api/v1/analytes/{hgb.pk}/merge/', {'target': hb.pk}, format='json')
        self.assertEqual(response.status_code, 400)


# ======================================================================
# AI — request format, consent, and fail-closed validation of answers
# ======================================================================

def ai_message(payload, stop_reason='end_turn'):
    return {'id': 'msg_test', 'type': 'message', 'role': 'assistant', 'model': 'claude-opus-5-5',
            'content': [{'type': 'text', 'text': json.dumps(payload)}], 'stop_reason': stop_reason,
            'stop_sequence': None, 'usage': {'input_tokens': 1, 'output_tokens': 1}}


class MockLabAnthropic:
    def __init__(self, responder):
        import anthropic
        self.requests = []

        def handler(request):
            body = json.loads(request.content)
            self.requests.append(body)
            return responder(body)
        self.client = anthropic.Anthropic(api_key=FAKE_KEY, max_retries=0,
                                          http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))

    def __enter__(self):
        self.patch = mock.patch.object(lab_ai, '_client', return_value=self.client)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


def pick(result, catalog_id, certainty='certain'):
    return {'result_id': result.pk, 'catalog_id': catalog_id, 'certainty': certainty}


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE, **AI_ON)
class AIExplanationTests(TestCase):
    """Explanations: the AI only picks ids from the closed catalog; the text
    shown comes from the reviewed catalog and fixed server templates."""

    def setUp(self):
        self.user = make_user()
        self.report = make_report(self.user, [('Glucose', '6.4', 'mmol/L', '3.9-5.8'),
                                              ('Hemoglobin', '130', 'g/L', '120-160')])
        self.glucose, self.hgb = self.report.results.all()

    def answer(self, items):
        return MockLabAnthropic(lambda body: httpx2.Response(200, json=ai_message({'items': items})))

    def test_no_call_without_consent(self):
        with self.answer([]) as mocked:
            with self.assertRaises(lab_ai.AIConsentRequired):
                services.explain(self.report, consent=False)
        self.assertEqual(mocked.requests, [])
        self.assertFalse(LabExplanation.objects.exists())

    @override_settings(AI_PROVIDER='none')
    def test_not_configured_means_no_call(self):
        with self.answer([]) as mocked:
            explanation = services.explain(self.report, consent=True)
        self.assertEqual(explanation.status, 'failed')
        self.assertEqual(mocked.requests, [])

    def test_only_confirmed_reports(self):
        draft = make_report(self.user, [('Glucose', '6', 'mmol/L', '')], status='draft')
        with self.assertRaises(ValueError):
            services.explain(draft, consent=True)

    def test_request_contains_only_names_and_units(self):
        self.user.first_name, self.user.last_name = 'Secretname', 'Secretsurname'
        self.user.save()
        with self.answer([pick(self.glucose, 'glucose')]) as mocked:
            services.explain(self.report, consent=True)
        body = mocked.requests[0]
        self.assertEqual(body['model'], 'claude-opus-5-5')
        schema = body['output_config']['format']['schema']
        item = schema['properties']['items']['items']
        self.assertEqual(set(item['properties']), {'result_id', 'catalog_id', 'certainty'})   # no free text
        self.assertIn('none', item['properties']['catalog_id']['enum'])
        self.assertNotIn('thinking', body)
        dumped = json.dumps(body, ensure_ascii=False)
        for private in ('Secretname', 'Secretsurname', 'anna@example.test', 'Synthetic Lab', '2025-01-10',
                        '6.4', '3.9-5.8', '120-160'):
            self.assertNotIn(private, dumped)
        self.assertIn('Glucose', dumped)

    def test_shown_text_is_catalog_and_templates_only(self):
        with self.answer([pick(self.glucose, 'glucose'), pick(self.hgb, 'hemoglobin')]):
            explanation = services.explain(self.report, consent=True)
        self.assertEqual(explanation.status, 'shown')
        self.assertEqual({tuple(sorted(i)) for i in explanation.items},
                         {('catalog_id', 'match', 'result_id')})           # ids only stored
        shown = services.render_explanation(self.report)
        glucose = [i for i in shown['items'] if i['result_id'] == self.glucose.pk][0]
        self.assertEqual(glucose['what_it_measures'], lab_catalog.BY_ID['glucose'].description)
        self.assertEqual(glucose['position_text'], lab_catalog.POSITION_TEXT['above'])
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.AI_CONSENT).exists())

    def test_c1_ai_text_in_any_language_cannot_be_shown(self):
        """C1: the old design showed AI text; a Russian diagnosis passed. Now any
        extra text is ignored and nothing AI-written reaches the page."""
        evil = 'У вас сахарный диабет, начните принимать метформин.'
        items = [{**pick(self.glucose, 'glucose'), 'plain_explanation': evil, 'what_it_measures': evil}]
        with self.answer(items):
            services.explain(self.report, consent=True)
        self.client.force_login(self.user)
        page = self.client.get(reverse('reports:detail', args=[self.report.pk])).content.decode()
        self.assertNotIn('диабет', page)
        self.assertNotIn('метформин', page)
        self.assertIn(lab_catalog.BY_ID['glucose'].description, page)
        self.assertNotIn('диабет', json.dumps(LabExplanation.objects.get().items, ensure_ascii=False))

    def test_h1_free_text_never_shown_even_if_schema_is_ignored(self):
        """H1: reassurance / diagnosis / spelled-out numbers in English were not caught.
        The answer can carry text only by breaking the schema — and it is discarded."""
        for text in ('You are healthy, nothing serious.', 'Your liver may be inflamed; consider fasting.',
                     'This points to prediabetes.', 'About five times higher than expected.'):
            accepted, _ = lab_ai.validate_explanation(
                {'items': [{**pick(self.glucose, 'glucose'), 'plain_explanation': text}]}, [self.glucose])
            self.assertEqual(accepted, [{'result_id': self.glucose.pk, 'catalog_id': 'glucose', 'match': 'name'}])
        for entry in lab_catalog.ENTRIES:   # reviewed catalog wording itself is neutral
            for banned in ('diagnos', 'disease', 'treat', 'medic', 'dose', 'normal', 'healthy', 'worry', 'you have'):
                self.assertNotIn(banned, entry.description.lower(), (entry.id, banned))

    def test_validation_fails_closed(self):
        results = [self.glucose, self.hgb]
        renamed = make_report(self.user, [('Blutzucker', '6.4', 'mmol/L', '3.9-5.8'),
                                          ('Mystery marker', '3', 'mmol/L', '1-5')])
        sugar, mystery = renamed.results.all()
        cases = [
            ('unknown result id', {'items': [{'result_id': 999999, 'catalog_id': 'glucose'}]}, [mystery], 0),
            ('id not in catalog', {'items': [pick(mystery, 'made_up_test')]}, [mystery], 0),
            ('none', {'items': [pick(mystery, 'none')]}, [mystery], 0),
            ('unit does not fit', {'items': [pick(mystery, 'hemoglobin')]}, [mystery], 0),
            ('uncertain pick', {'items': [pick(sugar, 'glucose', 'uncertain')]}, [sugar], 0),
            ('pick without certainty', {'items': [{'result_id': sugar.pk, 'catalog_id': 'glucose'}]}, [sugar], 0),
            ('duplicate picks', {'items': [pick(sugar, 'glucose'), pick(sugar, 'cholesterol')]}, [sugar], 0),
            ('garbage', {'items': 'nonsense'}, [mystery], 0),
            ('ai match accepted', {'items': [pick(sugar, 'glucose')]}, [sugar], 1),
        ]
        for label, payload, rows, expected in cases:
            accepted, missing = lab_ai.validate_explanation(payload, rows)
            self.assertEqual(len(accepted), expected, label)
            self.assertEqual(missing, len(rows) - expected, label)
        accepted, _ = lab_ai.validate_explanation({'items': [pick(sugar, 'glucose')]}, [sugar])
        self.assertEqual(accepted[0]['match'], 'ai_pending')     # needs the user's confirmation
        # The name says glucose: an AI pick of another entry is ignored, the name match is used.
        accepted, _ = lab_ai.validate_explanation({'items': [pick(self.glucose, 'cholesterol')]}, [self.glucose])
        self.assertEqual(accepted, [{'result_id': self.glucose.pk, 'catalog_id': 'glucose', 'match': 'name'}])
        # A name of one catalog test can never be shown with another test's description.
        hdl = make_report(self.user, [('HDL', '1.2', 'mmol/L', '>1.0')]).results.get()
        accepted, _ = lab_ai.validate_explanation({'items': [pick(hdl, 'ldl')]}, [hdl])
        self.assertEqual([a['catalog_id'] for a in accepted], ['hdl'])
        # Name matches are accepted even if the AI says "none", but never with a wrong unit.
        accepted, _ = lab_ai.validate_explanation({'items': [pick(self.hgb, 'none')]}, results)
        self.assertEqual([a['catalog_id'] for a in accepted], ['glucose', 'hemoglobin'])
        odd = make_report(self.user, [('Glucose', '100', 'mg/mmol', '')]).results.get()
        self.assertEqual(lab_ai.validate_explanation({'items': [pick(odd, 'glucose')]}, [odd])[0], [])

    def test_partial_and_rejected(self):
        renamed = make_report(self.user, [('Mystery marker', '3', 'mmol/L', '1-5'),
                                          ('Glucose', '5', 'mmol/L', '3.9-5.8')])
        with self.answer([]):
            explanation = services.explain(renamed, consent=True)
        self.assertEqual(explanation.status, 'partial')
        self.assertEqual(explanation.rejected_count, 1)
        only_unknown = make_report(self.user, [('Mystery marker', '3', 'mmol/L', '1-5')])
        with self.answer([]):
            self.assertEqual(services.explain(only_unknown, consent=True).status, 'rejected')

    def test_h2_explanation_hidden_after_results_change(self):
        """H2: an old explanation must not be shown for changed results."""
        with self.answer([pick(self.glucose, 'glucose')]):
            services.explain(self.report, consent=True)
        self.assertEqual(services.render_explanation(self.report)['state'], 'current')
        before = services.snapshot(self.report.pk)
        self.glucose.value_text = '5.0'
        self.glucose.save()
        services.mark_edited(self.report, before=before)
        self.report.refresh_from_db()
        self.assertEqual(services.render_explanation(self.report)['state'], 'stale')
        services.confirm(self.report)   # re-confirmed with a different value
        self.report.refresh_from_db()
        shown = services.render_explanation(self.report)
        self.assertEqual(shown['state'], 'stale')
        self.assertEqual(shown['items'], [])
        self.client.force_login(self.user)
        page = self.client.get(reverse('reports:detail', args=[self.report.pk]))
        self.assertContains(page, 'changed after this explanation')
        self.assertNotContains(page, lab_catalog.POSITION_TEXT['above'])
        api = APIClient()
        api.force_authenticate(self.user)
        data = api.get(f'/api/v1/lab-reports/{self.report.pk}/explanation/').json()['explanation']
        self.assertEqual((data['state'], data['items']), ('stale', []))

    def test_refusal_and_errors_store_failed_without_text(self):
        with MockLabAnthropic(lambda body: httpx2.Response(200, json=ai_message({'items': []}, 'refusal'))):
            explanation = services.explain(self.report, consent=True)
        self.assertEqual(explanation.status, 'failed')
        with MockLabAnthropic(lambda body: httpx2.Response(401, json={'type': 'error', 'error': {
                'type': 'authentication_error', 'message': 'invalid x-api-key'}})):
            explanation = services.explain(self.report, consent=True)
        self.assertEqual(explanation.status, 'failed')
        self.assertNotIn(FAKE_KEY, explanation.message)

    def test_api_and_web_explanation(self):
        api = APIClient()
        api.force_authenticate(self.user)
        self.assertEqual(api.post(f'/api/v1/lab-reports/{self.report.pk}/explanation/', {}, format='json')
                         .status_code, 400)
        with self.answer([pick(self.glucose, 'glucose'), pick(self.hgb, 'hemoglobin')]):
            response = api.post(f'/api/v1/lab-reports/{self.report.pk}/explanation/', {'ai_consent': True},
                                format='json')
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual((data['status'], data['state']), ('shown', 'current'))
        self.assertIn('not a diagnosis', data['note'])
        self.assertEqual(data['items'][0]['what_it_measures'], lab_catalog.BY_ID['glucose'].description)
        self.client.force_login(self.user)
        page = self.client.get(reverse('reports:detail', args=[self.report.pk]))
        self.assertContains(page, lab_catalog.BY_ID['hemoglobin'].description)


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE, **AI_ON)
class AIExtractionTests(TestCase):
    def test_ai_row_fields_without_local_text_are_all_unverified(self):
        # Stage 7.2: without independent local text nothing is "verified" by the AI's own quote;
        # every filled field is marked AI-only and needs the user's explicit comparison.
        fields = services.ai_row_fields({'name': 'Glucose', 'value': '6.4', 'unit': 'mmol/L',
                                         'reference_range': '3.9-5.8', 'source_text': 'Glucose 6.4 mmol/L',
                                         'legible': True, 'issues': []})
        self.assertEqual(fields['ai_unverified_fields'], ['test name', 'result', 'unit', 'reference range'])
        self.assertIn(services.NOT_CHECKED, fields['recognition_issues'])
        fields = services.ai_row_fields({'name': 'Glucose', 'value': '6.4', 'unit': None, 'reference_range': None,
                                         'source_text': 'Glucose 6.4', 'legible': False, 'issues': []})
        self.assertEqual((fields['name'], fields['value_text']), ('', ''))

    def test_ai_scan_creates_draft_only(self):
        user = make_user()
        rows = [{'name': 'Glucose', 'value': '6.4', 'unit': 'mmol/L', 'reference_range': '3.9-5.8',
                 'source_text': 'Glucose 6.4 mmol/L 3.9-5.8', 'legible': True, 'issues': []}]
        payload = {'lab_name': 'Synthetic Lab', 'collected_on': '2025-02-01', 'rows': rows}
        with MockLabAnthropic(lambda body: httpx2.Response(200, json=ai_message(payload))) as mocked:
            from apps.prescriptions.validators import check_upload
            report = services.create_from_upload(user, check_upload(lab_upload()), 'ai', ai_consent=True)
        self.assertEqual(len(mocked.requests), 1)
        self.assertEqual(report.status, 'draft')
        self.assertIsNotNone(report.ai_consent_at)
        result = report.results.get()
        self.assertFalse(result.verified)
        self.assertEqual(result.flag, 'above')
        self.assertFalse(LabAnalyte.objects.exists())


# ======================================================================
# Stage 7.1 — M3: history of confirmed reports
# ======================================================================

def review_data(report, overrides=None, verified=True, action='save'):
    overrides = overrides or {}
    data = {'rep-title': report.title, 'rep-lab_name': report.lab_name,
            'rep-collected_on': report.collected_on.isoformat() if report.collected_on else '',
            'rep-notes': report.notes, 'action': action}
    rows = list(report.results.all())
    data.update({'items-TOTAL_FORMS': str(len(rows)), 'items-INITIAL_FORMS': str(len(rows)),
                 'items-MIN_NUM_FORMS': '0', 'items-MAX_NUM_FORMS': '200'})
    for i, r in enumerate(rows):
        data.update({f'items-{i}-id': str(r.pk), f'items-{i}-name': r.name,
                     f'items-{i}-value_text': overrides.get(r.name, r.value_text),
                     f'items-{i}-unit': r.unit, f'items-{i}-range_text': r.range_text})
        if verified:
            data[f'items-{i}-verified'] = 'on'
    return data


class HistoryTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.report = make_report(self.user, [('Glucose', '6.4', 'mmol/L', '3.9-5.8'),
                                              ('Hemoglobin', '130', 'g/L', '120-160')])

    def test_confirmation_keeps_a_snapshot(self):
        version = self.report.versions.get()
        self.assertEqual((version.number, version.kind), (1, 'confirmed'))
        self.assertEqual([r['value_text'] for r in version.snapshot['results']], ['6.4', '130'])

    def test_edit_after_confirmation_records_old_and_new_values(self):
        self.client.post(reverse('reports:review', args=[self.report.pk]),
                         review_data(self.report, {'Glucose': '5.9'}))
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, 'draft')
        edited = self.report.versions.get(kind='edited')
        self.assertEqual(edited.changes, [{'item': 'Glucose', 'field': 'value_text', 'label': 'Result',
                                           'old': '6.4', 'new': '5.9'}])
        # The first confirmed snapshot still holds the old value.
        self.assertEqual(self.report.versions.get(kind='confirmed').snapshot['results'][0]['value_text'], '6.4')
        # Audit log: field names and counts only — no values, no test names.
        log = AuditLog.objects.filter(action=AuditLog.Action.LAB_REPORT_UPDATE).latest('id')
        self.assertEqual(log.metadata['fields'], ['value_text'])
        self.assertEqual(log.metadata['rows_changed'], 1)
        self.assertTrue(log.metadata['after_confirmation'])
        dumped = json.dumps(log.metadata)
        for secret in ('6.4', '5.9', 'Glucose'):
            self.assertNotIn(secret, dumped)
        # Re-confirm → new snapshot; the page shows the history.
        self.client.post(reverse('reports:review', args=[self.report.pk]),
                         review_data(self.report, action='confirm'))
        self.assertEqual(list(self.report.versions.values_list('kind', flat=True)),
                         ['confirmed', 'edited', 'confirmed'])
        page = self.client.get(reverse('reports:detail', args=[self.report.pk]))
        self.assertContains(page, 'Edited after confirmation')
        self.assertContains(page, '5.9')

    def test_saving_without_changes_keeps_confirmation(self):
        self.client.post(reverse('reports:review', args=[self.report.pk]), review_data(self.report))
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, 'confirmed')
        self.assertFalse(self.report.versions.filter(kind='edited').exists())

    def test_api_edit_and_versions_endpoint(self):
        api = APIClient()
        api.force_authenticate(self.user)
        rows = [{'id': r.pk, 'name': r.name, 'value_text': r.value_text, 'unit': r.unit,
                 'range_text': r.range_text, 'verified': True} for r in self.report.results.all()]
        rows[1]['unit'] = 'g/dL'
        api.patch(f'/api/v1/lab-reports/{self.report.pk}/', {'results': rows}, format='json')
        versions = api.get(f'/api/v1/lab-reports/{self.report.pk}/versions/').json()
        self.assertEqual([v['kind'] for v in versions], ['edited', 'confirmed'])
        self.assertEqual(versions[0]['changes'][0]['field'], 'unit')
        other = APIClient()
        other.force_authenticate(make_user('other@example.test'))
        self.assertEqual(other.get(f'/api/v1/lab-reports/{self.report.pk}/versions/').status_code, 404)

    def test_removed_and_added_rows_are_recorded(self):
        before = services.snapshot(self.report.pk)
        self.report.results.get(name='Hemoglobin').delete()
        LabResult.objects.create(report=self.report, name='Ferritin', value_text='40', unit='ng/mL', verified=True)
        changes = services.mark_edited(self.report, before=before)
        self.assertEqual(sorted(c['field'] for c in changes), ['added', 'removed'])


# ======================================================================
# Stage 7.1 — H3 numbers, M1 guessed columns, M2 skipped rows / pages, L3 rotation
# ======================================================================

def cell_pdf(rows, rotate=0, xs=(60, 230, 300, 400)):
    """Synthetic 1-page PDF, each table cell its own text object. With rotate=90
    the content is drawn turned so that the DISPLAYED page reads normally."""
    ops = []
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            if cell is None:
                continue
            text = cell.replace('(', r'\(').replace(')', r'\)')
            if rotate == 90:     # displayed (X, Y-down) -> unrotated (x = Y, y = X)
                ops.append(f'BT /F1 11 Tf 0 1 -1 0 {60 + 24 * r} {xs[c]} Tm ({text}) Tj ET')
            else:
                ops.append(f'BT /F1 11 Tf {xs[c]} {780 - 24 * r} Td ({text}) Tj ET')
    stream = '\n'.join(ops).encode('latin-1')
    box = b'[0 0 595 842]'
    page = b'<< /Type /Page /Parent 2 0 R /MediaBox ' + box + (b' /Rotate %d' % rotate if rotate else b'') + \
        b' /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>'
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>', page,
            b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % i + body + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
    for off in offsets:
        out += b'%010d 00000 n \n' % off
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    return bytes(out)


def mixed_pdf():
    """Page 1 has a text layer, page 2 is a scan (image only)."""
    import io

    import pypdfium2 as pdfium
    out = pdfium.PdfDocument.new()
    for part in (cell_pdf([('Test', 'Result', 'Units', 'Reference range'), ('Glucose', '6.4', 'mmol/L', '3.9-5.8')]),
                 pdf_bytes(1)):
        src = pdfium.PdfDocument(part)
        out.import_pages(src)
        src.close()
    buffer = io.BytesIO()
    out.save(buffer)
    out.close()
    return buffer.getvalue()


def no_header(text):
    return parse_lines([line(text)]).results


class NumberAmbiguityTests(TestCase):
    def test_h3_thousands_or_decimal_is_never_guessed(self):
        from .parser import read_number
        self.assertEqual(read_number('6,4'), (Decimal('6.4'), False))
        self.assertEqual(read_number('0,123'), (Decimal('0.123'), False))
        self.assertEqual(read_number('12,25'), (Decimal('12.25'), False))
        for text in ('1,234', '6,500', '1,234.5', '1.234,5', '1,234,567', '1 234'):
            self.assertEqual(read_number(text), (None, True), text)
        self.assertTrue(parse_value('1,234').ambiguous)
        self.assertTrue(parse_range('4,000-11,000').ambiguous)
        self.assertFalse(parse_range('4,000-11,000').known)

    def test_h3_ambiguous_numbers_are_not_flagged_or_plotted(self):
        user = make_user()
        # Old behaviour: 1,234 -> 1.234 -> "below 150-400". Now: no number, no flag.
        report = make_report(user, [('Platelets', '1,234', '10^9/L', '150-400'),
                                    ('WBC', '6.5', '10^9/L', '4,000-11,000')], status='draft')
        platelets, wbc = report.results.all()
        self.assertIsNone(platelets.value_number)
        self.assertEqual(platelets.flag, 'unknown')
        self.assertIsNone(wbc.range_low)
        self.assertEqual(wbc.flag, 'unknown')
        problems = services.confirm(report)
        self.assertTrue(any('1,234' in p for p in problems))
        self.assertTrue(any('4,000-11,000' in p for p in problems))
        self.client.force_login(user)
        page = self.client.get(reverse('reports:review', args=[report.pk]))
        self.assertContains(page, 'can be read in two ways')
        # Rewritten unambiguously → can be confirmed, and compared.
        platelets.value_text = '1234'
        platelets.save()
        wbc.range_text = '4-11'
        wbc.save()
        self.assertEqual(services.confirm(report), [])
        platelets.refresh_from_db()
        self.assertEqual(platelets.flag, 'above')

    def test_h3_api_also_blocks_ambiguous(self):
        api = APIClient()
        api.force_authenticate(make_user())
        data = api.post('/api/v1/lab-reports/', {'results': [
            {'name': 'WBC', 'value_text': '6,500', 'unit': '/µL', 'range_text': '', 'verified': True}]},
            format='json').json()
        self.assertEqual(data['results'][0]['flag'], 'unknown')
        self.assertIsNone(data['results'][0]['value_number'])
        response = api.post(f"/api/v1/lab-reports/{data['id']}/confirm/")
        self.assertEqual(response.status_code, 400)

    def test_dot_with_three_decimals_is_ambiguous_too(self):
        # Stage 7.2: "1.234" is ambiguous exactly like "1,234" until the format is chosen.
        parsed = parse_lines([line('Glucose  5,6  mmol/L  3,9-6,1'), line('Platelets  1.234  10^9/L  150-400')])
        platelets = [r for r in parsed.results if r.name == 'Platelets'][0]
        self.assertTrue(platelets.value.ambiguous)
        self.assertIsNone(platelets.value.number)

    def test_signed_values_and_ranges(self):
        row = no_header('Base excess -1.5 mmol/L -2 - 2')[0]
        self.assertEqual((row.value.number, row.range.low, row.range.high), (Decimal('-1.5'), Decimal('-2'), Decimal('2')))
        self.assertEqual(compare(row.value, row.range), 'within')


class GuessedColumnTests(TestCase):
    def test_m1_range_is_never_taken_as_result(self):
        # Old behaviour: value 15, unit "-", range "150 ng/mL".
        row = no_header('Ferritin 15 - 150 ng/mL')[0]
        self.assertEqual((row.name, row.value.text, row.unit, row.range.text), ('Ferritin', '', 'ng/mL', '15 - 150'))
        self.assertTrue(any('result was left empty' in i for i in row.issues))

    def test_m1_lab_marks_are_not_units(self):
        row = no_header('Glucose 6.4 H mmol/L 3.9-5.8')[0]
        self.assertEqual((row.value.text, row.unit, row.range.text), ('6.4', 'mmol/L', '3.9-5.8'))
        self.assertTrue(any('laboratory mark (H)' in i for i in row.issues))

    def test_m1_every_guessed_row_says_so(self):
        for text in ('Hemoglobin 128 g/L 120-160', 'CRP <1 mg/L <5', 'Cholesterol 4.1 mmol/L от 3,0 до 5,2'):
            row = no_header(text)[0]
            self.assertTrue(any('columns were guessed' in i for i in row.issues), text)
        self.assertEqual(no_header('Cholesterol 4.1 mmol/L от 3,0 до 5,2')[0].range.high, Decimal('5.2'))
        qualitative = no_header('HBsAg not detected')[0]
        self.assertEqual((qualitative.name, qualitative.value.text), ('HBsAg', 'not detected'))

    def test_m1_header_mode_has_no_guess_warning(self):
        for row in parse_lines(table_lines()).results:
            self.assertFalse(any('columns were guessed' in i for i in row.issues))

    def test_m2_lines_with_numbers_are_not_dropped_silently(self):
        parsed = parse_lines([line('Biochemistry'), line('Hemoglobin 128 g/L 120-160'), line('12345 67'),
                              line('Patient: Test Person 01.02.1990')])
        # Stage 7.2: every unused line is listed (also headings); the patient line never is.
        self.assertEqual(parsed.skipped, ['Biochemistry', '12345 67'])
        self.assertEqual(len(parsed.results), 1)


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class PdfPageTests(TestCase):
    ROWS = [('Test', 'Result', 'Units', 'Reference range'), ('Hemoglobin', '128', 'g/L', '120-160'),
            ('Ferritin', None, 'ng/mL', '15-150'), ('Glucose', '6.4', 'mmol/L', '3.9-5.8')]

    def test_l3_rotated_page_reads_rows_and_columns(self):
        for rotate in (0, 90):
            result = ocr.recognise_document(cell_pdf(self.ROWS, rotate), 'application/pdf', layout=True)
            rows = [(r.name, r.value.text, r.unit, r.range.text) for r in parse_lines(result.lines).results]
            self.assertEqual(rows, [('Hemoglobin', '128', 'g/L', '120-160'), ('Ferritin', '', 'ng/mL', '15-150'),
                                    ('Glucose', '6.4', 'mmol/L', '3.9-5.8')], rotate)

    def test_m2_scanned_page_in_text_pdf_is_reported_without_engine(self):
        with override_settings(OCR_PROVIDER='none'):
            result = ocr.recognise_document(mixed_pdf(), 'application/pdf', layout=True)
        self.assertEqual(result.unread_pages, [2])
        self.assertEqual(result.engine, 'pdf_text')

    def test_m2_scanned_page_in_text_pdf_is_ocrd_with_engine(self):
        class Fake:
            name = 'fake'

            @staticmethod
            def recognise_png(png, page=1):
                return [ocr.OCRLine('Ferritin', 0.99, page, x=0.1, y=0.1, w=0.1, h=0.02)]
        with mock.patch.object(ocr, 'get_engine', return_value=Fake):
            result = ocr.recognise_document(mixed_pdf(), 'application/pdf', layout=True)
        self.assertEqual(result.unread_pages, [])
        self.assertEqual(result.engine, 'pdf_text+fake')
        self.assertIn('Ferritin', result.text)
        self.assertEqual({l.page for l in result.lines}, {1, 2})

    def test_m2_unread_pages_shown_on_review(self):
        user = make_user()
        self.client.force_login(user)
        with override_settings(OCR_PROVIDER='none'):
            self.client.post(reverse('reports:scan'), {
                'document': lab_upload('mixed.pdf', mixed_pdf(), 'application/pdf'), 'method': 'local'})
        report = LabReport.objects.get()
        self.assertEqual(report.unread_pages, [2])
        self.assertIn('Page(s) 2', report.recognition_message)
        self.assertContains(self.client.get(reverse('reports:review', args=[report.pk])),
                            'could not be read on this server')

    def test_l1_long_text_cut_is_announced(self):
        self.assertEqual(services._keep_text('x' * 10), ('x' * 10, False))
        kept, cut = services._keep_text('x' * (services.MAX_RECOGNISED_TEXT + 1))
        self.assertTrue(cut)
        self.assertEqual(len(kept), services.MAX_RECOGNISED_TEXT)

    def test_l2_lab_recognition_label(self):
        self.assertEqual(LabReport.Recognition.NOTHING_FOUND.label, 'No results found')


# ======================================================================
# Stage 7.1 — M4: AI extraction is checked against LOCAL recognition
# ======================================================================

OCR_LINES = ['Hemoglobin  128  g/L  120-160', 'Glucose  6,4  mmol/L  3,9-5,8', 'Ferritin  40  ng/mL  15-150']
OCR_ROWS = parse_lines([line(t) for t in OCR_LINES]).results


def ai_row(name, value, unit, rng, source='', legible=True):
    return {'name': name, 'value': value, 'unit': unit, 'reference_range': rng, 'source_text': source,
            'legible': legible, 'issues': []}


class AIExtractionCheckTests(TestCase):
    def test_m4_values_must_be_in_the_locally_read_row(self):
        fields = services.ai_row_fields(ai_row('Glucose', '7.1', 'mmol/L', '3,9-5,8',
                                               source='Glucose 7.1 mmol/L 3,9-5,8'), OCR_ROWS)
        self.assertEqual(fields['value_text'], '')            # invented value, even though AI "quoted" it
        self.assertEqual(fields['range_text'], '3,9-5,8')
        self.assertEqual(fields['source_text'], 'Glucose  6,4  mmol/L  3,9-5,8')   # local text, not AI's

    def test_m4_value_from_another_row_is_dropped(self):
        fields = services.ai_row_fields(ai_row('Glucose', '128', 'mmol/L', '3,9-5,8'), OCR_ROWS)
        self.assertEqual(fields['value_text'], '')

    def test_m4_whole_tokens_only(self):
        fields = services.ai_row_fields(ai_row('Glucose', '4', 'mmol/L', ''), OCR_ROWS)   # "4" is inside "6,4"
        self.assertEqual(fields['value_text'], '')
        weak = services.ai_row_fields(ai_row('Glucose', '4', '', '', source='Glucose 6.4'))
        self.assertIn('result', weak['ai_unverified_fields'])   # no local text: must be compared by the user

    def test_m4_printed_decimal_separator_is_kept(self):
        fields = services.ai_row_fields(ai_row('Glucose', '6.4', 'mmol/L', '3.9-5.8'), OCR_ROWS)
        self.assertEqual((fields['value_text'], fields['range_text']), ('6,4', '3,9-5,8'))

    def test_m4_unknown_name_gets_no_values(self):
        fields = services.ai_row_fields(ai_row('Troponin', '0.01', 'ng/mL', '<0.04'), OCR_ROWS)
        self.assertEqual((fields['name'], fields['value_text'], fields['unit'], fields['range_text']),
                         ('Troponin', '', '', ''))
        self.assertTrue(any('not found by local text recognition' in i for i in fields['recognition_issues']))

    def test_m4_without_local_text_rows_are_marked_unchecked(self):
        fields = services.ai_row_fields(ai_row('Glucose', '6.4', 'mmol/L', '', source='Glucose 6.4 mmol/L'))
        self.assertEqual(fields['value_text'], '6.4')
        self.assertIn(services.NOT_CHECKED, fields['recognition_issues'])

    @override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE, **AI_ON)
    def test_m4_full_scan_checks_values_lab_name_and_date(self):
        from apps.prescriptions.validators import check_upload
        payload = {'lab_name': 'Invented Lab', 'collected_on': '2025-02-01', 'rows': [
            ai_row('Glucose', '6.4', 'mmol/L', '3,9-5,8'), ai_row('Hemoglobin', '999', 'g/L', '120-160')]}
        local = ocr.OCRResult(engine='test', lines=[line(t) for t in ['Synthetic Lab', 'Collected: 01.02.2025']
                                                     + OCR_LINES])
        with MockLabAnthropic(lambda body: httpx2.Response(200, json=ai_message(payload))), \
                mock.patch.object(services, '_local_text', return_value=local):
            report = services.create_from_upload(make_user(), check_upload(lab_upload()), 'ai', ai_consent=True)
        self.assertEqual(report.lab_name, '')                       # not printed → dropped
        self.assertEqual(report.collected_on, datetime.date(2025, 2, 1))   # printed as 01.02.2025
        glucose, hgb = report.results.all()
        self.assertEqual(glucose.value_text, '6,4')
        self.assertEqual(hgb.value_text, '')                        # 999 is not on the document
        self.assertIn('compared with the same field read by local text recognition', report.recognition_message)
        self.assertFalse(glucose.verified)


# ======================================================================
# Stage 7.1 — M5: analyte grouping needs the user's explicit decision
# ======================================================================

class AnalyteGroupingTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_m5_automatic_grouping_only_for_the_same_name(self):
        from .models import name_key
        self.assertEqual(name_key(' Glucose  '), name_key('glucose'))
        self.assertNotEqual(name_key('Neutrophils %'), name_key('Neutrophils #'))
        self.assertNotEqual(name_key('Glucose (fasting)'), name_key('Glucose fasting'))
        make_report(self.user, [('Neutrophils %', '55', '', ''), ('Neutrophils #', '3.1', '', '')], group=False)
        self.assertEqual(LabAnalyte.objects.count(), 0)      # Stage 7.2: nothing grouped automatically
        self.assertEqual(services.pending_grouping(self.user).count(), 2)

    def test_m5_web_merge_needs_confirmation_page(self):
        make_report(self.user, [('HGB', '130', 'g/L', '120-160')])
        make_report(self.user, [('Hemoglobin', '135', 'g/L', '120-160')], day=datetime.date(2025, 4, 1))
        hgb, hb = LabAnalyte.objects.get(name='HGB'), LabAnalyte.objects.get(name='Hemoglobin')
        url = reverse('reports:analyte_merge', args=[hgb.pk])
        page = self.client.get(url, {'target': hb.pk})
        self.assertContains(page, 'Are these the same laboratory test?')
        self.client.post(url, {'target': hb.pk})                          # no explicit "yes"
        self.assertTrue(LabAnalyte.objects.filter(pk=hgb.pk).exists())
        self.client.post(url, {'target': hb.pk, 'confirm': 'yes'})
        self.assertFalse(LabAnalyte.objects.filter(pk=hgb.pk).exists())
        self.assertEqual(len(services.series(self.user, hb)), 2)

    def test_m5_merge_is_remembered_and_reversible(self):
        make_report(self.user, [('HGB', '130', 'g/L', '120-160')])
        make_report(self.user, [('Hemoglobin', '135', 'g/L', '120-160')], day=datetime.date(2025, 4, 1))
        hgb, hb = LabAnalyte.objects.get(name='HGB'), LabAnalyte.objects.get(name='Hemoglobin')
        merge = services.merge_analytes(self.user, hgb, hb)
        make_report(self.user, [('HGB', '128', 'g/L', '120-160')], day=datetime.date(2025, 6, 1))
        self.assertEqual(len(services.series(self.user, hb)), 3)         # new report joins automatically
        self.assertFalse(LabAnalyte.objects.filter(name='HGB').exists())
        self.client.post(reverse('reports:analyte_unmerge', args=[hb.pk, merge.pk]))
        restored = LabAnalyte.objects.get(name='HGB')
        self.assertEqual(len(services.series(self.user, restored)), 2)
        self.assertEqual(len(services.series(self.user, hb)), 1)
        merge.refresh_from_db()
        self.assertIsNotNone(merge.undone_at)
        make_report(self.user, [('HGB', '131', 'g/L', '120-160')], day=datetime.date(2025, 7, 1))
        self.assertEqual(len(services.series(self.user, restored)), 3)    # no longer redirected
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.LAB_ANALYTE_UNMERGE).exists())

    def test_m5_api_merge_requires_confirm_and_supports_undo(self):
        make_report(self.user, [('HGB', '130', 'g/L', '120-160')])
        make_report(self.user, [('Hemoglobin', '135', 'g/L', '120-160')])
        hgb, hb = LabAnalyte.objects.get(name='HGB'), LabAnalyte.objects.get(name='Hemoglobin')
        api = APIClient()
        api.force_authenticate(self.user)
        response = api.post(f'/api/v1/analytes/{hgb.pk}/merge/', {'target': hb.pk}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('confirm', response.json()['detail'])
        response = api.post(f'/api/v1/analytes/{hgb.pk}/merge/', {'target': hb.pk, 'confirm': True}, format='json')
        merge_id = response.json()['merge_id']
        self.assertEqual(api.get(f'/api/v1/analytes/{hb.pk}/merges/').json()[0]['name'], 'HGB')
        other = APIClient()
        other.force_authenticate(make_user('other@example.test'))
        self.assertEqual(other.post(f'/api/v1/analytes/{hb.pk}/merges/{merge_id}/undo/').status_code, 404)
        self.assertEqual(api.post(f'/api/v1/analytes/{hb.pk}/merges/{merge_id}/undo/').status_code, 200)
        self.assertTrue(LabAnalyte.objects.filter(name='HGB').exists())

    def test_m5_different_units_still_refused(self):
        make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')])
        make_report(self.user, [('Glucose', '92', 'mg/dL', '')])
        a, b = LabAnalyte.objects.order_by('unit')
        response = self.client.get(reverse('reports:analyte_merge', args=[a.pk]), {'target': b.pk})
        self.assertRedirects(response, reverse('reports:analyte', args=[a.pk]))
        self.client.post(reverse('reports:analyte_merge', args=[a.pk]), {'target': b.pk, 'confirm': 'yes'})
        self.assertEqual(LabAnalyte.objects.count(), 2)


# ======================================================================
# Stage 7.1 — low-priority fixes
# ======================================================================

class LowPriorityTests(TestCase):
    def test_l5_pdf_sent_to_ai_has_no_document_metadata(self):
        import pypdfium2 as pdfium

        from apps.ai_assistant.services import claude_client
        content = text_pdf(['Hemoglobin 128 g/L 120-160 synthetic text layer'])
        content = content.replace(b'trailer\n<<', b'trailer\n<< /Info 9 0 R').replace(
            b'%PDF-1.4\n', b'%PDF-1.4\n9 0 obj\n<< /Author (Secret Person) /Title (Patient Secret Person) >>\nendobj\n')
        before = pdfium.PdfDocument(content)
        self.assertEqual(before.get_metadata_dict()['Author'], 'Secret Person')
        before.close()
        data, media_type = claude_client.prepare_document(content, 'application/pdf')
        self.assertEqual(media_type, 'application/pdf')
        self.assertNotIn(b'Secret', data)
        after = pdfium.PdfDocument(data)
        self.assertIn('Hemoglobin', after[0].get_textpage().get_text_bounded())   # text layer kept
        after.close()

    def test_l4_tesseract_gives_table_cells_with_positions(self):
        import sys
        import types
        fake = types.ModuleType('pytesseract')
        fake.Output = types.SimpleNamespace(DICT='dict')
        fake.get_languages = lambda config='': ['eng']
        words = [  # (text, left, top) on an 800x600 image, height 20
            ('Test', 40, 50), ('Result', 320, 50), ('Units', 440, 50), ('Reference', 560, 50), ('range', 650, 50),
            ('Glucose', 40, 100), ('6.4', 320, 100), ('mmol/L', 440, 100), ('3.9-5.8', 560, 100),
            ('Ferritin', 40, 150), ('ng/mL', 440, 150), ('15-150', 560, 150)]
        line_no = {50: 1, 100: 2, 150: 3}
        fake.image_to_data = lambda image, lang, config, output_type: {
            'text': [w[0] for w in words], 'conf': ['95'] * len(words), 'block_num': [1] * len(words),
            'par_num': [1] * len(words), 'line_num': [line_no[w[2]] for w in words],
            'left': [w[1] for w in words], 'top': [w[2] for w in words],
            'width': [len(w[0]) * 10 for w in words], 'height': [20] * len(words)}
        with mock.patch.dict(sys.modules, {'pytesseract': fake}), \
                mock.patch('shutil.which', return_value='/usr/bin/tesseract'), \
                mock.patch.object(ocr.sys, 'platform', 'linux'), override_settings(OCR_PROVIDER='auto'):
            result = ocr.recognise_document(png_bytes((800, 600)), 'image/png', layout=True)
            plain = ocr.recognise_document(png_bytes((800, 600)), 'image/png')
        self.assertTrue(all(l.has_box for l in result.lines))
        rows = [(r.name, r.value.text, r.unit, r.range.text) for r in parse_lines(result.lines).results]
        self.assertEqual(rows, [('Glucose', '6.4', 'mmol/L', '3.9-5.8'), ('Ferritin', '', 'ng/mL', '15-150')])
        self.assertEqual(plain.lines[1].text, 'Glucose  6.4  mmol/L  3.9-5.8')   # Stage 4 path unchanged

    @unittest.skipUnless(ocr.MacVisionEngine.is_available(), 'Apple Vision is only available on macOS')
    def test_l6_real_apple_vision_reads_a_synthetic_table(self):
        from PIL import Image, ImageDraw, ImageFont
        import io
        image = Image.new('RGB', (1400, 520), 'white')
        draw = ImageDraw.Draw(image)
        try:
            font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf', 30)
        except OSError:
            font = ImageFont.load_default()
        rows = [('Test', 'Result', 'Units', 'Reference range'), ('Hemoglobin', '128', 'g/L', '120-160'),
                ('Glucose', '6.4', 'mmol/L', '3.9-5.8'), ('Ferritin', None, 'ng/mL', '15-150')]
        for r, row in enumerate(rows):
            for c, x in enumerate((60, 500, 700, 950)):
                if row[c]:
                    draw.text((x, 60 + r * 90), row[c], fill='black', font=font)
        buffer = io.BytesIO()
        image.save(buffer, 'PNG')
        result = ocr.recognise_document(buffer.getvalue(), 'image/png', layout=True)
        parsed = {r.name: r for r in parse_lines(result.lines).results}
        self.assertEqual((parsed['Glucose'].value.text, parsed['Glucose'].unit, parsed['Glucose'].range.text),
                         ('6.4', 'mmol/L', '3.9-5.8'))
        self.assertEqual(parsed['Ferritin'].value.text, '')     # missing cell stays empty
        self.assertEqual(parsed['Ferritin'].range.text, '15-150')


# ======================================================================
# Stage 7.2 — final safety patch
# ======================================================================

@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class NumberFormat72Tests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_both_separators_ambiguous_without_format(self):
        from .parser import read_number
        for text in ('1.234', '1,234', '12.345', '-1.234', '1,234.5', '1.234,5', '1 234'):
            self.assertEqual(read_number(text), (None, True), text)
        for text, expected in (('6.4', '6.4'), ('6,4', '6.4'), ('0.123', '0.123'), ('1.0250', '1.0250'),
                               ('1234.567', '1234.567'), ('12,25', '12.25')):
            self.assertEqual(read_number(text), (Decimal(expected), False), text)
        self.assertEqual(read_number('1.234', 'dot'), (Decimal('1.234'), False))
        self.assertEqual(read_number('1.234', 'comma'), (Decimal('1234'), False))
        self.assertEqual(read_number('1,234', 'dot'), (Decimal('1234'), False))
        self.assertEqual(read_number('1.234,5', 'comma'), (Decimal('1234.5'), False))
        self.assertEqual(read_number('1.234,5', 'dot'), (None, True))     # inconsistent with the format
        self.assertTrue(parse_range('1.000-2.000').ambiguous)
        self.assertEqual(parse_range('1.000-2.000', 'comma').high, Decimal('2000'))

    def test_ambiguous_blocks_classification_chart_and_confirmation_until_format_chosen(self):
        report = make_report(self.user, [('Platelets', '1.234', '10^9/L', '150-400'),
                                         ('Sodium', '140', 'mmol/L', '1.000-2.000')], status='draft')
        platelets, sodium = report.results.all()
        self.assertEqual((platelets.value_number, platelets.flag), (None, 'unknown'))
        self.assertIsNone(sodium.range_high)
        self.assertTrue(services.confirm(report))                      # blocked
        data = review_data(report)
        data['rep-number_format'] = 'comma'                            # explicit choice by the user
        self.client.post(reverse('reports:review', args=[report.pk]), {**data, 'action': 'confirm'})
        report.refresh_from_db()
        platelets.refresh_from_db()
        sodium.refresh_from_db()
        self.assertEqual(report.status, 'confirmed')
        self.assertEqual((platelets.value_number, platelets.flag), (Decimal('1234'), 'above'))
        self.assertEqual(sodium.range_high, Decimal('2000'))
        self.assertEqual(platelets.value_text, '1.234')                # text kept as printed
        # Changing the format later re-reads the numbers and is part of the history.
        services.track_as_new(self.user, platelets)
        report.number_format = 'dot'
        before = services.snapshot(report.pk)
        report.save()
        services.mark_edited(report, before=before)
        platelets.refresh_from_db()
        self.assertEqual(platelets.value_number, Decimal('1.234'))
        self.assertEqual(report.versions.filter(kind='edited').first().changes[0]['field'], 'number_format')

    def test_api_number_format(self):
        api = APIClient()
        api.force_authenticate(self.user)
        data = api.post('/api/v1/lab-reports/', {'results': [
            {'name': 'WBC', 'value_text': '6,500', 'unit': '/µL', 'range_text': '4,000-11,000', 'verified': True}]},
            format='json').json()
        self.assertIsNone(data['results'][0]['value_number'])
        self.assertTrue(data['results'][0]['number_warnings'])
        data = api.patch(f"/api/v1/lab-reports/{data['id']}/", {'number_format': 'dot'}, format='json').json()
        self.assertEqual(data['results'][0]['value_number'], 6500.0)
        self.assertEqual(data['results'][0]['flag'], 'within')

    def test_original_text_is_kept_and_correction_recorded(self):
        with mock.patch.object(ocr, 'status', return_value=OCR_ON), \
                mock.patch.object(services.ocr, 'recognise_document',
                                  return_value=ocr.OCRResult(engine='test', lines=table_lines())):
            self.client.post(reverse('reports:scan'), {'document': lab_upload(), 'method': 'local'})
        report = LabReport.objects.get()
        glucose = report.results.get(name='Glucose')
        self.assertEqual(glucose.value_original, '6.4')
        self.client.post(reverse('reports:review', args=[report.pk]), review_data(report, {'Glucose': '6.5',
                                                                                            'Ferritin': '40'}))
        glucose.refresh_from_db()
        self.assertEqual((glucose.value_original, glucose.value_text), ('6.4', '6.5'))
        self.assertEqual(glucose.corrections, [('Result', '6.4', '6.5')])
        page = self.client.get(reverse('reports:review', args=[report.pk]))
        self.assertContains(page, 'read “6.4”, now “6.5”')
        api = APIClient()
        api.force_authenticate(self.user)
        api.patch(f'/api/v1/lab-reports/{report.pk}/', {'results': [
            {'id': glucose.pk, 'name': 'Glucose', 'value_text': '6.6', 'value_original': '9.9'}]}, format='json')
        glucose.refresh_from_db()
        self.assertEqual(glucose.value_original, '6.4')                # read-only


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE, **AI_ON)
class CatalogConfirmation72Tests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.report = make_report(self.user, [('Blutzucker', '6.4', 'mmol/L', '3.9-5.8'),
                                              ('Glucose', '5.0', 'mmol/L', '3.9-5.8')])
        self.sugar, self.glucose = self.report.results.all()

    def answer(self, items):
        return MockLabAnthropic(lambda body: httpx2.Response(200, json=ai_message({'items': items})))

    def test_ai_suggestion_shows_no_description_until_user_confirms(self):
        with self.answer([pick(self.sugar, 'glucose')]):
            services.explain(self.report, consent=True)
        shown = services.render_explanation(self.report)
        sugar = [i for i in shown['items'] if i['result_id'] == self.sugar.pk][0]
        self.assertTrue(sugar['pending'])
        self.assertNotIn('what_it_measures', sugar)
        page = self.client.get(reverse('reports:detail', args=[self.report.pk])).content.decode()
        self.assertIn('The AI suggests this may be the test “Glucose”', page)
        self.assertEqual(page.count(lab_catalog.BY_ID['glucose'].description), 1)   # only the name-matched row
        self.client.post(reverse('reports:explanation_match', args=[self.report.pk, self.sugar.pk]),
                         {'decision': 'accept'})
        sugar = [i for i in services.render_explanation(self.report)['items'] if i['result_id'] == self.sugar.pk][0]
        self.assertEqual((sugar['pending'], sugar['match']), (False, 'user'))
        page = self.client.get(reverse('reports:detail', args=[self.report.pk])).content.decode()
        self.assertEqual(page.count(lab_catalog.BY_ID['glucose'].description), 2)
        # Remembered: next time no question, even if the AI answers "none".
        with self.answer([pick(self.sugar, 'none')]):
            explanation = services.explain(self.report, consent=True)
        self.assertIn({'result_id': self.sugar.pk, 'catalog_id': 'glucose', 'match': 'user'}, explanation.items)

    def test_rejected_suggestion_is_not_suggested_again(self):
        with self.answer([pick(self.sugar, 'glucose')]):
            services.explain(self.report, consent=True)
        services.decide_match(self.user, self.report, self.sugar.pk, False)
        self.assertEqual([i['result_id'] for i in services.render_explanation(self.report)['items']],
                         [self.glucose.pk])
        with self.answer([pick(self.sugar, 'glucose')]):
            explanation = services.explain(self.report, consent=True)
        self.assertEqual([i['result_id'] for i in explanation.items], [self.glucose.pk])

    def test_unit_match_alone_is_not_enough(self):
        mystery = make_report(self.user, [('Mystery marker', '3', 'mmol/L', '')]).results.get()
        accepted, _ = lab_ai.validate_explanation({'items': [pick(mystery, 'glucose', 'uncertain')]}, [mystery])
        self.assertEqual(accepted, [])
        accepted, _ = lab_ai.validate_explanation({'items': [pick(mystery, 'glucose')]}, [mystery])
        self.assertEqual(accepted[0]['match'], 'ai_pending')        # still only a suggestion
        key = (services.name_key(mystery.name), services.unit_key(mystery.unit), 'glucose')
        self.assertEqual(lab_ai.validate_explanation({'items': [pick(mystery, 'glucose')]}, [mystery],
                                                     {key: False})[0], [])

    def test_api_match_and_isolation(self):
        with self.answer([pick(self.sugar, 'glucose')]):
            services.explain(self.report, consent=True)
        other = APIClient()
        other.force_authenticate(make_user('other@example.test'))
        url = f'/api/v1/lab-reports/{self.report.pk}/explanation/match/'
        self.assertEqual(other.post(url, {'result_id': self.sugar.pk, 'accept': True}, format='json').status_code, 404)
        api = APIClient()
        api.force_authenticate(self.user)
        self.assertEqual(api.post(url, {'result_id': self.sugar.pk}, format='json').status_code, 400)
        data = api.post(url, {'result_id': self.sugar.pk, 'accept': True}, format='json').json()
        self.assertTrue(any(i['result_id'] == self.sugar.pk and i['match'] == 'user' for i in data['items']))
        from .models import LabCatalogMatch
        self.assertEqual(LabCatalogMatch.objects.filter(user=self.user).count(), 1)

    def test_no_decision_on_stale_explanation(self):
        with self.answer([pick(self.sugar, 'glucose')]):
            services.explain(self.report, consent=True)
        before = services.snapshot(self.report.pk)
        self.sugar.value_text = '6.5'
        self.sugar.save()
        services.mark_edited(self.report, before=before)
        services.confirm(self.report)
        self.report.refresh_from_db()
        with self.assertRaises(ValueError):
            services.decide_match(self.user, self.report, self.sugar.pk, True)


class Grouping72Tests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_nothing_is_grouped_automatically(self):
        report = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')], group=False)
        self.assertFalse(LabAnalyte.objects.exists())
        self.assertEqual(services.pending_grouping(self.user).count(), 1)
        self.assertContains(self.client.get(reverse('reports:detail', args=[report.pk])), 'Add to your test history')
        self.assertEqual(self.client.get(reverse('reports:analytes')).status_code, 200)

    def test_confirmed_mapping_is_reused_only_for_same_name_and_unit(self):
        first = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')], group=False)
        analyte = services.track_as_new(self.user, first.results.get())
        self.assertIsNotNone(analyte.confirmed_at)
        later = make_report(self.user, [('glucose ', '5.4', 'mmol/L', ''), ('Glucose', '92', 'mg/dL', ''),
                                        ('Glucose (fasting)', '5.0', 'mmol/L', '')], group=False,
                            day=datetime.date(2025, 3, 1))
        same, other_unit, other_name = later.results.all()
        self.assertEqual(same.analyte_id, analyte.pk)                  # reused: same name and unit
        self.assertIsNone(other_unit.analyte_id)                       # different unit: needs a decision
        self.assertIsNone(other_name.analyte_id)                       # different name: needs a decision
        self.assertEqual({r.pk for r in services.grouping_options(self.user, other_name)}, {analyte.pk})
        self.assertEqual(list(services.grouping_options(self.user, other_unit)), [])

    def test_unconfirmed_old_analyte_is_not_reused(self):
        LabAnalyte.objects.create(user=self.user, name='Glucose', unit='mmol/L', name_key='glucose',
                                  unit_key='mmol/l')                    # e.g. created before Stage 7.2
        report = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')], group=False)
        self.assertIsNone(report.results.get().analyte_id)

    def test_assign_keeps_original_name_is_remembered_and_reversible(self):
        base = make_report(self.user, [('Hemoglobin', '135', 'g/L', '')])
        hb = LabAnalyte.objects.get()
        report = make_report(self.user, [('HGB', '130', 'g/L', '')], group=False, day=datetime.date(2025, 2, 1))
        result = report.results.get()
        self.client.post(reverse('reports:group', args=[report.pk]), {'result': result.pk, 'choice': str(hb.pk)})
        result.refresh_from_db()
        self.assertEqual((result.analyte_id, result.name), (hb.pk, 'HGB'))     # original name preserved
        self.assertEqual([p['name'] for p in services.series(self.user, hb)], ['Hemoglobin', 'HGB'])
        self.assertContains(self.client.get(reverse('reports:analyte', args=[hb.pk])), 'as “HGB”')
        third = make_report(self.user, [('HGB', '128', 'g/L', '')], group=False, day=datetime.date(2025, 3, 1))
        self.assertEqual(third.results.get().analyte_id, hb.pk)                # remembered decision
        self.client.post(reverse('reports:ungroup', args=[report.pk, result.pk]))
        result.refresh_from_db()
        self.assertIsNone(result.analyte_id)                                   # reversible, result kept
        self.assertEqual(services.pending_grouping(self.user, report).count(), 1)
        self.assertEqual(base.results.get().analyte_id, hb.pk)

    def test_different_unit_cannot_join(self):
        make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')])
        mmol = LabAnalyte.objects.get()
        report = make_report(self.user, [('Glucose', '92', 'mg/dL', '')], group=False)
        with self.assertRaises(ValueError):
            services.assign_to(self.user, report.results.get(), mmol)
        self.client.post(reverse('reports:group', args=[report.pk]), {'result': report.results.get().pk,
                                                                     'choice': str(mmol.pk)})
        self.assertIsNone(report.results.get().analyte_id)

    def test_api_grouping_and_isolation(self):
        report = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')], group=False)
        rid = report.results.get().pk
        other = APIClient()
        other.force_authenticate(make_user('other@example.test'))
        self.assertEqual(other.post(f'/api/v1/lab-results/{rid}/group/', {'new': True}, format='json').status_code, 404)
        self.assertEqual(other.get('/api/v1/lab-results/pending-grouping/').json(), [])
        api = APIClient()
        api.force_authenticate(self.user)
        self.assertEqual(api.post(f'/api/v1/lab-results/{rid}/group/', {}, format='json').status_code, 400)
        analyte = api.post(f'/api/v1/lab-results/{rid}/group/', {'new': True}, format='json').json()['analyte']
        self.assertEqual(LabAnalyte.objects.get(pk=analyte).name, 'Glucose')
        self.assertEqual(api.post(f'/api/v1/lab-results/{rid}/ungroup/').json(), {'analyte': None})

    def test_draft_results_cannot_be_grouped(self):
        report = make_report(self.user, [('Glucose', '5.1', 'mmol/L', '')], status='draft')
        with self.assertRaises(ValueError):
            services.track_as_new(self.user, report.results.get())


class OCRCompleteness72Tests(TestCase):
    QUALITATIVE = [('HBsAg', 'Positive'), ('HCV', 'Negative'), ('HIV', 'not detected'), ('RNA', 'Detected'),
                   ('Антитела', 'Положительно'), ('HBsAg', 'Отрицательно'), ('ВИЧ', 'Не обнаружено'),
                   ('РНК', 'Обнаружено'), ('Protein', '+'), ('Ketones', '-'), ('Glucose', '++')]

    def test_qualitative_results_without_header(self):
        for name, value in self.QUALITATIVE:
            rows = no_header(f'{name} {value}')
            self.assertEqual([(r.name, r.value.text) for r in rows], [(name, value)], value)
            self.assertEqual(compare(rows[0].value, rows[0].range), 'not_numeric')

    def test_qualitative_results_with_header(self):
        lines = [line('Test', x=0.05, y=0.1), line('Result', x=0.4, y=0.1), line('Units', x=0.55, y=0.1)]
        for i, (name, value) in enumerate(self.QUALITATIVE):
            lines += [line(name, x=0.05, y=0.2 + i * 0.04), line(value, x=0.4, y=0.2 + i * 0.04)]
        rows = [(r.name, r.value.text) for r in parse_lines(lines).results]
        self.assertEqual(rows, self.QUALITATIVE)

    def test_unreadable_and_non_numeric_rows_are_kept_or_listed(self):
        rows = no_header('Ferritin ??? ng/mL 15-150')
        self.assertEqual((rows[0].name, rows[0].value.text, rows[0].range.text), ('Ferritin', '', '15-150'))
        self.assertTrue(any('could not be read' in i for i in rows[0].issues))
        lines = [line('Test', x=0.05, y=0.1), line('Result', x=0.4, y=0.1),
                 line('Urine color', x=0.05, y=0.2), line('Yellow', x=0.4, y=0.2),
                 line('Ferritin', x=0.05, y=0.25), line('???', x=0.4, y=0.25),
                 line('Biochemistry', x=0.05, y=0.3),
                 line('Bilirubin', x=0.05, y=0.35, ), line('1?', x=0.4, y=0.35)]
        lines[-1].confidence = 0.2
        parsed = parse_lines(lines)
        names = [r.name for r in parsed.results]
        self.assertIn('Urine color', names)                         # text result kept
        ferritin = [r for r in parsed.results if r.name == 'Ferritin'][0]
        self.assertEqual(ferritin.value.text, '')
        self.assertTrue(any('could not be read' in i for i in ferritin.issues))
        self.assertTrue(any(r.name == '' and r.issues for r in parsed.results))   # low-confidence row kept empty
        self.assertEqual(parsed.skipped, ['Biochemistry'])
        plain = parse_lines([line('Urine color Yellow'), line('Patient: Test Person')])
        self.assertEqual(plain.skipped, ['Urine color Yellow'])     # never discarded silently


class FieldVerification72Tests(TestCase):
    def test_range_boundary_is_never_accepted_as_result(self):
        fields = services.ai_row_fields(ai_row('Glucose', '3,9', 'mmol/L', '3,9-5,8'), OCR_ROWS)
        self.assertEqual(fields['value_text'], '')
        self.assertTrue(any('read the result differently' in i for i in fields['recognition_issues']))
        self.assertEqual(fields['range_text'], '3,9-5,8')

    def test_unit_must_match_the_unit_field(self):
        fields = services.ai_row_fields(ai_row('Glucose', '6,4', '3,9-5,8', ''), OCR_ROWS)
        self.assertEqual(fields['unit'], '')

    def test_missing_local_field_keeps_ai_value_unverified_and_blocks_confirmation(self):
        local = parse_lines(table_lines()).results            # Ferritin has no value locally
        fields = services.ai_row_fields(ai_row('Ferritin', '40', 'ng/mL', '15-150'), local)
        self.assertEqual(fields['value_text'], '40')
        self.assertEqual(fields['ai_unverified_fields'], ['result'])
        user = make_user()
        report = LabReport.objects.create(user=user, source='ai')
        result = LabResult.objects.create(report=report, verified=True, was_recognised=True, **fields)
        self.assertTrue(any('AI-read result' in p for p in services.confirm(report)))
        result.ai_fields_checked = True
        result.save()
        self.assertEqual(services.confirm(report), [])

    def test_web_form_shows_and_saves_the_extra_check(self):
        user = make_user()
        self.client.force_login(user)
        report = LabReport.objects.create(user=user, source='ai')
        LabResult.objects.create(report=report, name='Glucose', value_text='6.4', unit='mmol/L',
                                 was_recognised=True, ai_unverified_fields=['result'])
        page = self.client.get(reverse('reports:review', args=[report.pk]))
        self.assertContains(page, 'I compared the AI-only fields with the document')
        data = review_data(report, action='confirm')
        self.client.post(reverse('reports:review', args=[report.pk]), data)
        report.refresh_from_db()
        self.assertEqual(report.status, 'draft')
        data['items-0-ai_fields_checked'] = 'on'
        self.client.post(reverse('reports:review', args=[report.pk]), data)
        report.refresh_from_db()
        self.assertEqual(report.status, 'confirmed')

    def test_duplicate_names_are_flagged(self):
        local = parse_lines([line('Glucose  6,4  mmol/L  3,9-5,8'), line('Glucose  7,0  mmol/L  3,9-5,8')]).results
        fields = services.ai_row_fields(ai_row('Glucose', '7,0', 'mmol/L', ''), local)
        self.assertEqual(fields['value_text'], '7,0')
        self.assertTrue(any('more than once' in i for i in fields['recognition_issues']))


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class PrivacyHistory72Tests(TestCase):
    def setUp(self):
        self.owner = make_user('owner@example.test')
        self.other = make_user('other@example.test')
        self.report = make_report(self.owner, [('Glucose', '6.4', 'mmol/L', '3.9-5.8'), ('HGB', '130', 'g/L', '')])
        before = services.snapshot(self.report.pk)
        g = self.report.results.get(name='Glucose')
        g.value_text = '6.5'
        g.save()
        services.mark_edited(self.report, before=before)
        services.confirm(self.report)
        make_report(self.owner, [('Hemoglobin', '135', 'g/L', '')])
        self.merge = services.merge_analytes(self.owner, LabAnalyte.objects.get(name='HGB'),
                                             LabAnalyte.objects.get(name='Hemoglobin'))

    def test_versions_and_merges_are_owner_only(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('reports:detail', args=[self.report.pk])).status_code, 404)
        target = self.merge.target
        self.assertEqual(self.client.post(reverse('reports:analyte_unmerge', args=[target.pk, self.merge.pk]))
                         .status_code, 404)
        api = APIClient()
        api.force_authenticate(self.other)
        self.assertEqual(api.get(f'/api/v1/lab-reports/{self.report.pk}/versions/').status_code, 404)
        self.assertEqual(api.get(f'/api/v1/analytes/{target.pk}/merges/').status_code, 404)
        self.merge.refresh_from_db()
        self.assertTrue(self.merge.is_active)

    def test_report_deletion_removes_its_history(self):
        from .models import LabReportVersion
        self.assertTrue(LabReportVersion.objects.filter(report=self.report).exists())
        report_id = self.report.pk
        services.delete_report(self.report)
        self.assertFalse(LabReportVersion.objects.filter(report_id=report_id).exists())
        self.assertFalse(LabExplanation.objects.filter(report_id=report_id).exists())
        self.assertEqual(LabReportVersion.objects.filter(user=self.owner).count(), 1)  # the other report's

    def test_account_deletion_removes_all_lab_data_and_files(self):
        import os

        from .models import LabCatalogMatch, LabReportVersion
        self.client.force_login(self.owner)
        self.client.post(reverse('reports:scan'), {'document': lab_upload(), 'method': 'none'})
        LabCatalogMatch.objects.create(user=self.owner, name='Glucose', name_key='glucose', unit_key='mmol/l',
                                       catalog_id='glucose', accepted=True)
        path = LabDocument.objects.get().file.path
        self.assertTrue(os.path.exists(path))
        self.owner.delete()
        for model in (LabReport, LabResult, LabDocument, LabAnalyte, LabExplanation, LabReportVersion,
                      LabCatalogMatch):
            self.assertFalse(model.objects.exists(), model.__name__)
        from .models import LabAnalyteMerge
        self.assertFalse(LabAnalyteMerge.objects.exists())
        self.assertFalse(os.path.exists(path))

    @override_settings(**AI_ON)
    def test_no_medical_data_in_application_logs(self):
        import logging
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(self.format(record) + (repr(record.args) if record.args else ''))
        handler = Capture(level=logging.DEBUG)
        loggers = [logging.getLogger(n) for n in ('', 'django', 'apps', 'anthropic', 'httpx2', 'httpcore2')]
        for lg in loggers:
            lg.addHandler(handler)
        try:
            self.client.force_login(self.owner)
            with mock.patch.object(ocr, 'status', return_value=OCR_ON), \
                    mock.patch.object(services.ocr, 'recognise_document',
                                      return_value=ocr.OCRResult(engine='test', lines=table_lines())):
                self.client.post(reverse('reports:scan'), {'document': lab_upload(), 'method': 'local'})
            with mock.patch.object(services.ocr, 'recognise_document', side_effect=ocr.OCRFailed('x')), \
                    mock.patch.object(ocr, 'status', return_value=OCR_ON):
                self.client.post(reverse('reports:scan'), {'document': lab_upload(), 'method': 'local'})
            scanned = LabReport.objects.filter(source='local_ocr').first()
            self.client.post(reverse('reports:review', args=[scanned.pk]), review_data(scanned, action='confirm'))
            api = APIClient()
            api.force_authenticate(self.owner)
            api.post(f'/api/v1/lab-reports/{scanned.pk}/confirm/')
            api.patch(f'/api/v1/lab-reports/{self.report.pk}/', {'collected_on': '2999-01-01'}, format='json')
            for responder in (lambda body: httpx2.Response(200, json=ai_message({'items': []})),
                              lambda body: httpx2.Response(401, json={'type': 'error', 'error': {
                                  'type': 'authentication_error', 'message': 'invalid Glucose 6.4'}}),
                              lambda body: httpx2.Response(529, json={'type': 'error', 'error': {
                                  'type': 'overloaded_error', 'message': 'Glucose 6.4 mmol/L'}})):
                with MockLabAnthropic(responder):
                    services.explain(self.report, consent=True)
        finally:
            for lg in loggers:
                lg.removeHandler(handler)
        self.assertTrue(records)                                   # something was logged (warnings, 4xx)
        dumped = '\n'.join(records)
        for secret in ('Glucose', '6.4', '6.5', 'mmol', 'Hemoglobin', '3.9-5.8', 'HGB', FAKE_KEY):
            self.assertNotIn(secret, dumped, secret)
        self.assertGreaterEqual(logging.getLogger('django.db.backends').getEffectiveLevel(), logging.WARNING)


class DocumentDeletion72Tests(TestCase):
    @override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
    def test_deleting_the_document_also_removes_unused_document_lines(self):
        user = make_user()
        self.client.force_login(user)
        self.client.post(reverse('reports:scan'), {'document': lab_upload(), 'method': 'none'})
        report = LabReport.objects.get()
        report.skipped_lines = ['Biochemistry']
        report.recognised_text = 'Biochemistry'
        report.save()
        self.assertContains(self.client.get(reverse('reports:review', args=[report.pk])), 'did not become result rows')
        services.delete_document(report)
        report.refresh_from_db()
        self.assertEqual((report.skipped_lines, report.recognised_text), ([], ''))
