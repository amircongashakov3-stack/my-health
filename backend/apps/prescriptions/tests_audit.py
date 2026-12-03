"""Stage 4 audit — OCR portability, AI request format and fallback, prescription
safety and file security. Only synthetic data; no real AI API is contacted
(HTTP is intercepted with an in-process mock transport)."""

import base64
import atexit
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import types
from io import StringIO
from unittest import mock

import httpx2
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APIClient

from apps.ai_assistant.services import ocr, prescription_ai
from apps.prescriptions import checks, services
from apps.prescriptions.models import Prescription, PrescriptionDocument, PrescriptionItem
from apps.prescriptions.parser import parse_lines
from apps.prescriptions.tests import SAMPLE_LINES, fake_ocr, make_user, pdf_bytes, png_bytes, upload

TMP_PRIVATE = tempfile.mkdtemp(prefix='myhealth-audit-private-')
atexit.register(shutil.rmtree, TMP_PRIVATE, True)  # files are not rolled back with the DB
FAKE_KEY = 'sk-test-placeholder-not-real-0000'
AI_ON = dict(AI_PROVIDER='anthropic', AI_API_KEY=FAKE_KEY, AI_MODEL='claude-opus-5-5',
             AI_FALLBACK_MODEL='claude-opus-5')


def text_pdf(lines):
    """A minimal 1-page PDF with a real text layer (synthetic content)."""
    ops = ['BT', '/F1 14 Tf', '60 780 Td', '20 TL']
    ops += ['(' + line.replace('(', r'\(').replace(')', r'\)') + ') Tj T*' for line in lines] + ['ET']
    stream = '\n'.join(ops).encode('latin-1')
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R '
            b'/Resources << /Font << /F1 5 0 R >> >> >>',
            b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % i + obj + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
    for off in offsets:
        out += b'%010d 00000 n \n' % off
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    return bytes(out)


PDF_LINES = ['TEST PRESCRIPTION (synthetic)', 'Rp: Metformin 850 mg tablets',
             'S. 1 tablet twice a day with meals']


def linux_without_ocr():
    """Simulate a Linux server with no OCR engine installed."""
    return mock.patch.multiple(
        'apps.ai_assistant.services.ocr',
        MacVisionEngine=mock.DEFAULT, TesseractEngine=mock.DEFAULT,
    )


class _NoEngines:
    def __enter__(self):
        self.patch = mock.patch.dict(ocr.ENGINES, {}, clear=True)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


# ======================================================================
# 1. OCR portability
# ======================================================================

@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class OCRPortabilityTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_PRIVATE, ignore_errors=True)

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_vision_is_unavailable_off_macos(self):
        with mock.patch.object(ocr.sys, 'platform', 'linux'):
            self.assertFalse(ocr.MacVisionEngine.is_available())

    def test_tesseract_unavailable_without_program(self):
        with mock.patch('shutil.which', return_value=None):
            self.assertFalse(ocr.TesseractEngine.is_available())

    def test_status_without_engine_explains_clearly(self):
        with _NoEngines():
            status = ocr.status()
        self.assertTrue(status['available'])        # PDFs with text still work
        self.assertFalse(status['images'])
        self.assertIn('cannot be read on this server', status['message'])

    def test_photo_rejected_with_clear_message_when_no_engine(self):
        with _NoEngines():
            response = self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'local'})
            page = self.client.get(reverse('prescriptions:scan'))
        self.assertIn('Photos cannot be read on this server', response.context['form'].errors['method'][0])
        self.assertFalse(Prescription.objects.exists())
        self.assertContains(page, 'no text recognition engine is installed')

    def test_text_pdf_still_read_without_engine(self):
        with _NoEngines():
            self.client.post(reverse('prescriptions:scan'), {
                'document': upload('rx.pdf', text_pdf(PDF_LINES), 'application/pdf'), 'method': 'local'})
        rx = Prescription.objects.get()
        self.assertEqual((rx.recognition_provider, rx.recognition_status), ('pdf_text', 'ok'))
        self.assertEqual(rx.items.get().medicine_name, 'Metformin')

    def test_scanned_pdf_without_engine_ends_as_draft_with_message(self):
        with _NoEngines():
            self.client.post(reverse('prescriptions:scan'), {
                'document': upload('rx.pdf', pdf_bytes(1), 'application/pdf'), 'method': 'local'})
        rx = Prescription.objects.get()
        self.assertEqual(rx.recognition_status, 'unavailable')
        self.assertIn('no text recognition engine', rx.recognition_message)
        self.assertEqual(rx.items.count(), 0)

    def test_api_photo_without_engine_returns_400(self):
        api = APIClient()
        api.force_authenticate(self.user)
        with _NoEngines():
            response = api.post(reverse('prescriptions_api:prescription-scan'),
                                {'document': upload(), 'method': 'local'}, format='multipart')
            status = api.get(reverse('prescriptions_api:prescription-scanner')).json()
        self.assertEqual(response.status_code, 400)
        self.assertIn('method', response.json())
        self.assertFalse(status['local_ocr']['images'])

    def test_tesseract_engine_groups_words_and_uses_weakest_confidence(self):
        fake = types.ModuleType('pytesseract')
        fake.Output = types.SimpleNamespace(DICT='dict')
        fake.get_languages = lambda config='': ['eng', 'rus', 'osd']
        calls = {}

        def image_to_data(image, lang, config, output_type):
            calls.update(lang=lang, config=config)
            return {
                'text': ['Rp:', 'Amoxicillin', '500', 'mg', '', 'S.', '1', 'capsule'],
                'conf': ['96', '91', '95', '97', '-1', '90', '40', '88'],
                'block_num': [1] * 8, 'par_num': [1] * 8,
                'line_num': [1, 1, 1, 1, 1, 2, 2, 2],
                'top': [10, 10, 10, 10, 10, 60, 60, 60],
            }
        fake.image_to_data = image_to_data
        with mock.patch.dict(sys.modules, {'pytesseract': fake}), \
                mock.patch('shutil.which', return_value='/usr/bin/tesseract'), \
                mock.patch.object(ocr.sys, 'platform', 'linux'), \
                override_settings(OCR_PROVIDER='auto'):
            engine = ocr.get_engine()
            self.assertIs(engine, ocr.TesseractEngine)
            self.assertEqual(engine.languages(), ['en-US', 'ru-RU'])
            result = ocr.recognise_document(png_bytes(), 'image/png')
        self.assertEqual(result.engine, 'tesseract')
        self.assertEqual([line.text for line in result.lines], ['Rp: Amoxicillin 500 mg', 'S. 1 capsule'])
        self.assertAlmostEqual(result.lines[1].confidence, 0.40)
        self.assertEqual(calls['lang'], 'eng+rus')
        self.assertIn('load_system_dawg=0', calls['config'])  # no dictionary "correction"

    def test_auto_prefers_apple_vision_on_macos(self):
        if not ocr.MacVisionEngine.is_available():
            self.skipTest('Apple Vision only on macOS')
        with override_settings(OCR_PROVIDER='auto'):
            self.assertIs(ocr.get_engine(), ocr.MacVisionEngine)

    def test_engine_crash_is_reported_without_document_text(self):
        class Broken:
            name, label = 'broken', 'Broken'

            @staticmethod
            def is_available():
                return True

            @staticmethod
            def recognise_png(png, page=1):
                raise RuntimeError('secret Amoxicillin text')
        with mock.patch.dict(ocr.ENGINES, {'broken': Broken}, clear=True), \
                self.assertLogs('apps.ai_assistant.services.ocr', level='ERROR') as logs:
            with self.assertRaises(ocr.OCRFailed):
                ocr.recognise_document(png_bytes(), 'image/png')
        self.assertNotIn('Amoxicillin', ' '.join(logs.output))


# ======================================================================
# 2. AI integration — the real SDK builds the request; HTTP is mocked
# ======================================================================

def ai_response(payload=None, model='claude-opus-5-5', stop_reason='end_turn'):
    payload = payload if payload is not None else {'doctor_name': None, 'clinic_name': None,
                                                   'issued_on': None, 'items': []}
    return {'id': 'msg_test', 'type': 'message', 'role': 'assistant', 'model': model,
            'content': [{'type': 'text', 'text': json.dumps(payload)}],
            'stop_reason': stop_reason, 'stop_sequence': None,
            'usage': {'input_tokens': 1, 'output_tokens': 1}}


class MockAnthropic:
    """An anthropic.Anthropic client whose HTTP traffic stays in-process."""

    def __init__(self, responder):
        import anthropic
        self.requests = []

        def handler(request):
            self.requests.append(request)
            return responder(request, json.loads(request.content))
        self.client = anthropic.Anthropic(
            api_key=FAKE_KEY, max_retries=0,
            http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))

    def __enter__(self):
        self.patch = mock.patch.object(prescription_ai, '_client', return_value=self.client)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


def jpeg_with_gps():
    image = Image.new('RGB', (3000, 1200), 'white')
    exif = Image.Exif()
    exif[0x010F] = 'TestCam'                # Make
    exif[0x8825] = {1: 'N', 2: (41.0, 18.0, 0.0)}  # GPS latitude
    buffer = io.BytesIO()
    image.save(buffer, 'JPEG', exif=exif)
    return buffer.getvalue()


@override_settings(**AI_ON)
class AIRequestFormatTests(TestCase):
    def test_request_shape_matches_messages_api(self):
        with MockAnthropic(lambda req, body: httpx2.Response(200, json=ai_response())) as mocked:
            prescription_ai.extract_prescription(text_pdf(PDF_LINES), 'application/pdf', consent=True)
        request = mocked.requests[0]
        body = json.loads(request.content)
        self.assertEqual((request.method, request.url.path), ('POST', '/v1/messages'))
        self.assertIn('server-side-fallback-2026-07-01', request.headers['anthropic-beta'])
        self.assertEqual(body['model'], 'claude-opus-5-5')
        self.assertEqual(body['fallbacks'], 'default')
        self.assertEqual(body['output_config']['effort'], 'medium')
        self.assertEqual(body['output_config']['format']['type'], 'json_schema')
        self.assertEqual(body['max_tokens'], 16000)
        # Parameters that claude-opus-5-5 rejects must not be sent.
        for rejected in ('thinking', 'temperature', 'top_p', 'top_k', 'tool_choice', 'budget_tokens'):
            self.assertNotIn(rejected, body)
        content = body['messages'][0]['content']
        self.assertEqual([c['type'] for c in content], ['document', 'text'])
        self.assertEqual(content[0]['source']['media_type'], 'application/pdf')
        self.assertNotIn('\n', content[0]['source']['data'])

    def test_photo_is_reencoded_without_exif_and_within_limits(self):
        with MockAnthropic(lambda req, body: httpx2.Response(200, json=ai_response())) as mocked:
            prescription_ai.extract_prescription(jpeg_with_gps(), 'image/jpeg', consent=True)
        block = json.loads(mocked.requests[0].content)['messages'][0]['content'][0]
        self.assertEqual((block['type'], block['source']['media_type']), ('image', 'image/jpeg'))
        sent = base64.b64decode(block['source']['data'])
        self.assertLessEqual(len(sent), prescription_ai.AI_IMAGE_MAX_BYTES)
        with Image.open(io.BytesIO(sent)) as image:
            self.assertLessEqual(max(image.size), prescription_ai.AI_IMAGE_MAX_SIDE)
            self.assertEqual(dict(image.getexif()), {})  # GPS and camera data removed

    def test_output_schema_uses_supported_subset(self):
        unsupported = {'minimum', 'maximum', 'multipleOf', 'minLength', 'maxLength', 'pattern',
                       'minItems', 'maxItems', 'uniqueItems'}

        def walk(node, path='$'):
            if isinstance(node, dict):
                self.assertFalse(unsupported & set(node), path)
                self.assertNotIsInstance(node.get('type'), list, f'{path}: use anyOf, not type arrays')
                if node.get('type') == 'object':
                    self.assertIs(node.get('additionalProperties'), False, path)
                    self.assertEqual(set(node['required']), set(node['properties']), path)
                for key, value in node.items():
                    walk(value, f'{path}.{key}')
            elif isinstance(node, list):
                for i, value in enumerate(node):
                    walk(value, f'{path}[{i}]')
        walk(prescription_ai.OUTPUT_SCHEMA)

    def test_falls_back_when_main_model_unavailable(self):
        for status in (404, 529, 503):
            def responder(req, body, status=status):
                if body['model'] == 'claude-opus-5-5':
                    return httpx2.Response(status, json={'type': 'error', 'error': {
                        'type': 'not_found_error' if status == 404 else 'overloaded_error', 'message': 'x'}})
                return httpx2.Response(200, json=ai_response(model=body['model']))
            with MockAnthropic(responder) as mocked:
                result = prescription_ai.extract_prescription(png_bytes(), 'image/png', consent=True)
            self.assertEqual([json.loads(r.content)['model'] for r in mocked.requests],
                             ['claude-opus-5-5', 'claude-opus-5'], status)
            self.assertEqual(result.model, 'claude-opus-5')

    @override_settings(AI_FALLBACK_MODEL='')
    def test_without_fallback_model_unavailability_is_reported(self):
        def responder(req, body):
            return httpx2.Response(529, json={'type': 'error', 'error': {'type': 'overloaded_error', 'message': 'x'}})
        with MockAnthropic(responder) as mocked, self.assertRaises(prescription_ai.AIFailed):
            prescription_ai.extract_prescription(png_bytes(), 'image/png', consent=True)
        self.assertEqual(len(mocked.requests), 1)

    def test_rate_limit_and_bad_request_do_not_switch_model(self):
        for status, kind in ((429, 'rate_limit_error'), (400, 'invalid_request_error')):
            def responder(req, body, status=status, kind=kind):
                return httpx2.Response(status, json={'type': 'error', 'error': {'type': kind, 'message': 'x'}})
            with MockAnthropic(responder) as mocked, self.assertRaises(prescription_ai.AIFailed):
                prescription_ai.extract_prescription(png_bytes(), 'image/png', consent=True)
            self.assertEqual(len(mocked.requests), 1)

    def test_invalid_key_reports_not_connected(self):
        def responder(req, body):
            return httpx2.Response(401, json={'type': 'error', 'error': {'type': 'authentication_error', 'message': 'x'}})
        with MockAnthropic(responder), self.assertRaises(prescription_ai.AIUnavailable):
            prescription_ai.extract_prescription(png_bytes(), 'image/png', consent=True)

    def test_unexpected_result_shape_is_rejected(self):
        def responder(req, body):
            return httpx2.Response(200, json=ai_response(payload=['not', 'an', 'object']))
        with MockAnthropic(responder), self.assertRaises(prescription_ai.AIFailed):
            prescription_ai.extract_prescription(png_bytes(), 'image/png', consent=True)

    def test_nothing_is_sent_without_consent(self):
        with MockAnthropic(lambda req, body: httpx2.Response(200, json=ai_response())) as mocked:
            with self.assertRaises(prescription_ai.AIConsentRequired):
                prescription_ai.extract_prescription(png_bytes(), 'image/png', consent=False)
        self.assertEqual(mocked.requests, [])

    def test_key_and_document_never_logged_even_with_sdk_debug_logging(self):
        records = []

        class Collect(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))
        handler = Collect(level=logging.DEBUG)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        for name in prescription_ai.SDK_LOGGERS:       # as if ANTHROPIC_LOG=debug
            logging.getLogger(name).setLevel(logging.DEBUG)
        try:
            payload = {'doctor_name': 'Dr. Test', 'clinic_name': None, 'issued_on': None, 'items': [
                {'medicine_name': 'Amoxicillin', 'strength': '500 mg', 'form': 'capsule',
                 'instructions': None, 'quantity': None, 'duration': None,
                 'source_text': 'Amoxicillin 500 mg', 'legible': True, 'issues': []}]}

            def responder(req, body):
                if body['model'] == 'claude-opus-5-5':
                    return httpx2.Response(529, json={'type': 'error', 'error': {'type': 'overloaded_error',
                                                                                 'message': 'x'}})
                return httpx2.Response(200, json=ai_response(payload))
            document = text_pdf(PDF_LINES)
            with MockAnthropic(responder):
                prescription_ai.extract_prescription(document, 'application/pdf', consent=True)
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
            for name in prescription_ai.SDK_LOGGERS:
                logging.getLogger(name).setLevel(logging.WARNING)
        joined = '\n'.join(records)
        self.assertIn('HTTP 529', joined)          # the failure itself is logged…
        self.assertNotIn(FAKE_KEY, joined)          # …but never the key,
        self.assertNotIn('Amoxicillin', joined)     # the result,
        self.assertNotIn(base64.b64encode(document).decode()[:40], joined)  # or the document.


# ======================================================================
# 3. Prescription safety
# ======================================================================

class ParserSafetyTests(TestCase):
    def parse(self, *lines):
        return parse_lines([(line, 0.99) for line in lines])

    def test_doctor_not_taken_from_words_containing_dr(self):
        parsed = self.parse('Address: 12 Hydrant street', 'Rp: Amoxicillin 500 mg caps')
        self.assertEqual(parsed.doctor_name, '')

    def test_year_and_header_lines_are_not_medicines(self):
        self.assertEqual(self.parse('Дата: 2026 г.', 'Total: 3 g of tablets in pack',
                                    'Patient weight 70 kg').items, [])

    def test_count_and_form_line_is_instructions_not_a_medicine(self):
        parsed = self.parse('Rp: Metformin 850mg', '1 tablet twice a day')
        self.assertEqual(len(parsed.items), 1)
        self.assertEqual(parsed.items[0].instructions, '1 tablet twice a day')

    def test_latin_form_prefix_keeps_name_as_written(self):
        parsed = self.parse('Rp: Tab. Paracetamoli 500 mg', 'Rp.: Sol. Natrii chloridi 0,9% 200 ml')
        self.assertEqual([i.medicine_name for i in parsed.items], ['Paracetamoli', 'Natrii chloridi'])

    def test_no_dose_or_frequency_is_invented(self):
        parsed = self.parse('Rp: Testomycin tablets')
        item = parsed.items[0]
        self.assertEqual((item.strength, item.instructions), ('', ''))
        self.assertTrue(item.issues)


class AISafetyTests(TestCase):
    def test_illegible_item_gets_no_prefilled_values(self):
        fields = services.ai_item_fields({
            'medicine_name': 'Amoxicillin', 'strength': '500 mg', 'form': 'capsule',
            'instructions': '1 capsule', 'quantity': '20', 'duration': '7 days',
            'source_text': 'Am..cill.. 5?0 mg', 'legible': False, 'issues': []})
        for key in ('medicine_name', 'strength', 'instructions', 'quantity', 'duration', 'form'):
            self.assertEqual(fields[key], '', key)
        self.assertEqual(fields['source_text'], 'Am..cill.. 5?0 mg')
        self.assertIn('Hard to read', fields['recognition_issues'][0])

    def test_values_not_found_in_read_text_are_dropped(self):
        fields = services.ai_item_fields({
            'medicine_name': 'Amoxicillin', 'strength': '250 mg', 'form': 'capsule',
            'instructions': 'twice daily', 'quantity': None, 'duration': None,
            'source_text': 'Amoxicilin 500 mg caps', 'legible': True, 'issues': []})
        # Name "corrected" by the model and a different dose → not trusted.
        self.assertEqual((fields['medicine_name'], fields['strength'], fields['instructions']), ('', '', ''))
        self.assertEqual(len(fields['recognition_issues']), 3)

    def test_values_present_in_read_text_are_kept_as_written(self):
        fields = services.ai_item_fields({
            'medicine_name': 'Amoxicilin', 'strength': '500 mg', 'form': 'capsule',
            'instructions': '1 caps 3 times a day', 'quantity': None, 'duration': None,
            'source_text': 'Amoxicilin 500  mg caps. 1 caps 3 times a day', 'legible': True, 'issues': []})
        self.assertEqual(fields['medicine_name'], 'Amoxicilin')  # misspelling kept
        self.assertEqual(fields['strength'], '500 mg')
        self.assertEqual(fields['recognition_issues'], [])

    @override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE, **AI_ON)
    def test_ai_can_never_create_confirmed_or_verified_items(self):
        user = make_user()
        payload = {'doctor_name': None, 'clinic_name': None, 'issued_on': None, 'status': 'confirmed',
                   'items': [{'medicine_name': 'Testomycin', 'strength': '10 mg', 'form': 'tablet',
                              'instructions': None, 'quantity': None, 'duration': None,
                              'source_text': 'Testomycin 10 mg', 'legible': True, 'issues': [],
                              'verified': True}]}
        with MockAnthropic(lambda req, body: httpx2.Response(200, json=ai_response(payload))):
            rx = services.create_from_upload(user, _checked(), services.METHOD_AI, ai_consent=True)
        self.assertEqual(rx.status, 'draft')
        self.assertFalse(rx.items.get().verified)
        self.assertEqual(services.confirmation_problems(rx), ['Testomycin: tick “I checked this against the document”.'])

    @override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
    def test_confirming_creates_no_other_records(self):
        from apps.health.models import Measurement
        user = make_user()
        rx = services.create_manual(user)
        PrescriptionItem.objects.create(prescription=rx, medicine_name='Testomycin', verified=True)
        self.assertEqual(services.confirm(rx), [])
        self.assertEqual(Measurement.objects.count(), 0)
        self.assertEqual(PrescriptionItem.objects.count(), 1)


def _checked(content=None, name='rx.png', content_type='image/png'):
    from apps.prescriptions.validators import check_upload
    return check_upload(upload(name, content or png_bytes(), content_type))


# ======================================================================
# 4. File security
# ======================================================================

def isolated_private_root(test):
    """Give one test its own empty private folder (files are not rolled back with the DB)."""
    root = tempfile.mkdtemp(prefix='myhealth-audit-files-')
    override = override_settings(PRIVATE_MEDIA_ROOT=root)
    override.enable()
    test.addCleanup(override.disable)
    test.addCleanup(shutil.rmtree, root, True)
    return root


class FileSecurityTests(TestCase):
    def setUp(self):
        self.root = isolated_private_root(self)
        self.user = make_user()
        self.client.force_login(self.user)
        with mock.patch.object(ocr, 'recognise_document', return_value=fake_ocr(SAMPLE_LINES)):
            self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'local'})
        self.rx = Prescription.objects.get()
        self.path = self.rx.document.file.path

    def test_delete_document_only_keeps_medicines_and_removes_copies(self):
        url = reverse('prescriptions:document_delete', args=[self.rx.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url)
        self.rx.refresh_from_db()
        self.assertIsNone(self.rx.document)
        self.assertEqual(PrescriptionDocument.objects.count(), 0)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.rx.recognised_text, '')
        self.assertEqual(self.rx.items.count(), 2)
        self.assertFalse(self.rx.items.exclude(source_text='').exists())
        self.assertEqual(self.client.get(reverse('prescriptions:document', args=[self.rx.pk])).status_code, 404)

    def test_other_user_cannot_delete_document(self):
        self.client.force_login(make_user('other@example.test'))
        self.assertEqual(self.client.post(reverse('prescriptions:document_delete', args=[self.rx.pk])).status_code, 404)
        api = APIClient()
        api.force_authenticate(get_user_model().objects.get(email='other@example.test'))
        self.assertEqual(api.delete(reverse('prescriptions_api:prescription-document', args=[self.rx.pk])).status_code, 404)
        self.assertTrue(os.path.exists(self.path))

    def test_api_delete_document(self):
        api = APIClient()
        api.force_authenticate(self.user)
        url = reverse('prescriptions_api:prescription-document', args=[self.rx.pk])
        self.assertEqual(api.delete(url).status_code, 204)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(api.delete(url).status_code, 404)

    def test_failure_after_storing_leaves_no_orphan(self):
        before = set(PrescriptionDocument.objects.values_list('pk', flat=True))
        with mock.patch.object(Prescription.objects, 'create', side_effect=RuntimeError('db down')):
            with self.assertRaises(RuntimeError):
                services.create_from_upload(self.user, _checked(), services.METHOD_NONE)
        self.assertEqual(set(PrescriptionDocument.objects.values_list('pk', flat=True)), before)
        out = StringIO()
        call_command('cleanup_private_media', stdout=out)
        self.assertIn('Found 0 orphaned', out.getvalue())

    def test_cleanup_command_finds_and_deletes_orphans(self):
        folder = os.path.join(self.root, 'prescriptions', str(self.user.pk))
        orphan = os.path.join(folder, 'orphan.png')
        with open(orphan, 'wb') as handle:
            handle.write(png_bytes())
        out = StringIO()
        call_command('cleanup_private_media', stdout=out)
        self.assertIn('Found 1 orphaned', out.getvalue())
        self.assertTrue(os.path.exists(orphan))       # report only by default
        call_command('cleanup_private_media', '--delete', stdout=StringIO())
        self.assertFalse(os.path.exists(orphan))
        self.assertTrue(os.path.exists(self.path))    # real documents untouched

    def test_no_public_url_and_no_media_traversal(self):
        with self.assertRaises(ValueError):
            self.rx.document.file.url
        relative = self.rx.document.file.name
        for url in (f'/media/{relative}', f'/media/../private_media/{relative}',
                    f'/media/%2e%2e/private_media/{relative}'):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_system_check_rejects_private_folder_inside_public_one(self):
        from django.conf import settings
        with override_settings(PRIVATE_MEDIA_ROOT=os.path.join(settings.MEDIA_ROOT, 'private')):
            errors = checks.private_media_is_not_public(None)
        self.assertEqual([e.id for e in errors], ['prescriptions.E001'])
        self.assertEqual(checks.private_media_is_not_public(None), [])


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE, FILE_UPLOAD_MAX_MEMORY_SIZE=1024)
class TemporaryFileTests(TestCase):
    """Large uploads are spooled to a temp file; it must be gone after OCR or AI errors."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix='myhealth-upload-tmp-')
        self.user = make_user()
        self.client.force_login(self.user)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def post_large(self, **data):
        with override_settings(FILE_UPLOAD_TEMP_DIR=self.temp_dir):
            response = self.client.post(reverse('prescriptions:scan'),
                                        {'document': upload(content=png_bytes((1600, 1200))), **data})
            # As Django's test client does: closing the response must not close the test's DB connection
            # (on PostgreSQL close_old_connections would end the test transaction).
            from django.core.signals import request_finished
            from django.db import close_old_connections
            request_finished.disconnect(close_old_connections)
            try:
                response.close()
            finally:
                request_finished.connect(close_old_connections)
        return response

    def test_temp_upload_removed_after_ocr_failure(self):
        with mock.patch.object(ocr, 'recognise_document', side_effect=ocr.OCRFailed('engine error')):
            self.post_large(method='local')
        self.assertEqual(Prescription.objects.get().recognition_status, 'failed')
        self.assertEqual(os.listdir(self.temp_dir), [])

    @override_settings(**AI_ON)
    def test_temp_upload_removed_after_ai_failure(self):
        def responder(req, body):
            return httpx2.Response(500, json={'type': 'error', 'error': {'type': 'api_error', 'message': 'x'}})
        with MockAnthropic(responder):
            self.post_large(method='ai', ai_consent='on')
        rx = Prescription.objects.get()
        self.assertEqual(rx.recognition_status, 'failed')
        self.assertEqual(os.listdir(self.temp_dir), [])
        # The document itself is kept on purpose so the user can type the medicines.
        self.assertIsNotNone(rx.document)
