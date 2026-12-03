"""Google Gemini integration tests — fully offline (mock mode).

``GeminiClient.generate`` is replaced by a fake, so no request leaves the machine and the real key
from .env is never loaded in tests (settings force AI_PROVIDER='' under ``manage.py test``).
"""

import io
import json
import logging
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.ai_assistant.services import assistant, claude_client, gemini_client, prescription_ai
from apps.core.models import AuditLog

FAKE_KEY = 'gemini-test-placeholder-not-real-0000'
GEMINI_ON = dict(AI_PROVIDER='gemini', AI_API_KEY=FAKE_KEY, AI_MODEL='gemini-test-main',
                 AI_FALLBACK_MODEL='gemini-test-fallback', AI_DOCUMENT_REQUESTS_PER_HOUR=10)
User = get_user_model()


def png():
    buf = io.BytesIO()
    Image.new('RGB', (600, 400), 'white').save(buf, 'PNG')
    return buf.getvalue()


def response(payload, finish='STOP', model='gemini-test-main', text=None, block=None):
    return SimpleNamespace(
        candidates=[SimpleNamespace(finish_reason=finish)], text=json.dumps(payload) if text is None else text,
        prompt_feedback=SimpleNamespace(block_reason=block), model_version=model,
        usage_metadata=SimpleNamespace(prompt_token_count=120, candidates_token_count=45))


def api_error(code, message='synthetic error'):
    from google.genai import errors
    cls = errors.ClientError if code < 500 else errors.ServerError
    return cls(code, {'error': {'code': code, 'message': message, 'status': 'X'}})


class FakeGemini:
    """Records the provider-neutral request and its Gemini translation; answers from ``results``."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __enter__(self):
        def generate(client, kwargs):
            self.calls.append({'kwargs': kwargs, 'gemini': gemini_client.to_gemini(kwargs), 'client': client})
            item = self.results.pop(0) if len(self.results) > 1 else self.results[0]
            if isinstance(item, Exception):
                raise item
            return item
        self.patch = mock.patch.object(gemini_client.GeminiClient, 'generate', autospec=True, side_effect=generate)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


def make_user(email='gemini@example.test'):
    return User.objects.create_user(email=email, password='Synthetic-pass-2026!', first_name='Gem', last_name='Ini')


RX = {'doctor_name': 'Dr. Synthetic', 'clinic_name': 'Clinic', 'issued_on': '2026-11-20', 'items': [
    {'medicine_name': 'Amlodipine', 'strength': '5 mg', 'form': 'tablet', 'instructions': '1 tablet daily',
     'quantity': None, 'duration': None, 'source_text': 'Amlodipine 5 mg', 'legible': True, 'issues': []}]}
LAB = {'lab_name': 'Synthetic Lab', 'collected_on': '2026-11-20', 'rows': [
    {'name': 'Glucose', 'value': '5.4', 'unit': 'mmol/L', 'reference_range': '3.9-6.1',
     'source_text': 'Glucose 5.4 mmol/L 3.9-6.1', 'legible': True, 'issues': []}]}


class ConfigTests(TestCase):
    def test_tests_never_load_the_real_provider_or_key(self):
        self.assertEqual(settings.AI_PROVIDER, '')
        self.assertEqual(settings.AI_API_KEY, '')
        self.assertFalse(claude_client.is_configured())

    @override_settings(**GEMINI_ON)
    def test_gemini_configured_label_and_client_repr(self):
        self.assertTrue(claude_client.is_configured())
        self.assertEqual(claude_client.provider_label(), 'Google Gemini')
        self.assertEqual(prescription_ai.status()['provider'], 'Google Gemini')
        client = claude_client.make_client().with_options(timeout=30, max_retries=1)
        self.assertNotIn(FAKE_KEY, repr(client))
        self.assertEqual((client.timeout, client.max_retries), (30, 1))

    @override_settings(AI_PROVIDER='gemini', AI_API_KEY='')
    def test_missing_key_is_not_configured(self):
        self.assertFalse(claude_client.is_configured())

    def test_request_translation(self):
        import base64
        kwargs = claude_client.structured_request(
            'gemini-test-main', system='SYSTEM', schema={'type': 'object', 'properties': {}},
            content=[{'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg',
                                                  'data': base64.b64encode(b'jpegbytes').decode()}},
                     {'type': 'text', 'text': 'Read it'}], max_tokens=1000, effort='medium')
        kwargs['messages'] = [{'role': 'user', 'content': 'earlier question'},
                              {'role': 'assistant', 'content': [{'type': 'text', 'text': 'earlier answer'}]},
                              kwargs['messages'][0]]
        model, contents, config = gemini_client.to_gemini(kwargs)
        self.assertEqual(model, 'gemini-test-main')
        self.assertEqual([c.role for c in contents], ['user', 'model', 'user'])
        self.assertEqual(contents[2].parts[0].inline_data.data, b'jpegbytes')
        self.assertEqual(contents[2].parts[0].inline_data.mime_type, 'image/jpeg')
        self.assertEqual(config.system_instruction, 'SYSTEM')
        self.assertEqual(config.response_mime_type, 'application/json')
        self.assertEqual(config.response_json_schema, {'type': 'object', 'properties': {}})
        self.assertEqual(config.max_output_tokens, 1000 + 4096)
        self.assertIsNone(config.temperature)                       # Gemini 3+: default temperature (1.0)
        self.assertIsNone(config.thinking_config)                   # provider default thinking (no budget)
        kwargs['model'] = 'gemini-2.5-flash'                        # legacy family keeps budget + low temperature
        _, _, legacy = gemini_client.to_gemini(kwargs)
        self.assertEqual((legacy.temperature, legacy.thinking_config.thinking_budget, legacy.max_output_tokens),
                         (0.2, 2048, 1000 + 2048))


@override_settings(**GEMINI_ON)
class PrescriptionAndLabTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def scan_rx(self, **extra):
        return self.client.post(reverse('prescriptions:scan'), {
            'document': SimpleUploadedFile('rx.png', png(), content_type='image/png'), 'method': 'ai', **extra})

    def test_prescription_via_gemini_after_consent_only(self):
        from apps.prescriptions.models import Prescription
        with FakeGemini(response(RX)) as fake:
            self.scan_rx()                                     # no consent → nothing sent
            self.assertEqual(fake.calls, [])
            self.scan_rx(ai_consent='on')
        rx = Prescription.objects.get()
        self.assertEqual(rx.recognition_provider, 'gemini:gemini-test-main')
        self.assertEqual(list(rx.items.values_list('medicine_name', flat=True)), ['Amlodipine'])
        self.assertEqual(rx.status, 'draft')                   # still needs the user's confirmation
        sent = fake.calls[0]['gemini'][1][0].parts
        self.assertEqual(sent[0].inline_data.mime_type, 'image/jpeg')     # re-encoded photo (no EXIF)
        log = AuditLog.objects.get(action='ai_consent')
        self.assertEqual(log.metadata['provider'], 'Google Gemini')

    def test_lab_report_via_gemini(self):
        from apps.reports.models import LabReport
        with FakeGemini(response(LAB)):
            self.client.post(reverse('reports:scan'), {
                'document': SimpleUploadedFile('lab.png', png(), content_type='image/png'), 'method': 'ai',
                'ai_consent': 'on'})
        report = LabReport.objects.get()
        self.assertTrue(report.recognition_provider.startswith('gemini:'))
        self.assertEqual(report.status, 'draft')
        self.assertEqual(report.results.get().name, 'Glucose')

    def test_errors_are_mapped_and_key_never_logged(self):
        from apps.prescriptions.models import Prescription
        cases = [(api_error(401), 'unavailable', 'rejected the configured API key'),
                 (api_error(400, 'API key not valid. Please pass a valid API key.'), 'unavailable', 'rejected'),
                 (api_error(429), 'failed', 'busy'),
                 (api_error(400), 'failed', 'could not process'),
                 (TimeoutError('timed out'), 'failed', 'Could not reach'),
                 (response(RX, finish='SAFETY'), 'failed', 'declined'),
                 (response({}, block='SAFETY'), 'failed', 'declined'),
                 (response(RX, finish='MAX_TOKENS'), 'failed', 'incomplete'),
                 (response(None, text='not json'), 'failed', 'could not be read')]
        with self.assertLogs('apps.ai_assistant', level='WARNING') as logs:
            for exc, status, text in cases:
                Prescription.objects.all().delete()
                AuditLog.objects.filter(action='ai_consent').delete()
                with FakeGemini(exc):
                    self.scan_rx(ai_consent='on')
                rx = Prescription.objects.get()
                self.assertEqual(rx.recognition_status, status, exc)
                self.assertIn(text, rx.recognition_message, exc)
            logging.getLogger('apps.ai_assistant').warning('end')
        self.assertNotIn(FAKE_KEY, ' '.join(logs.output))
        self.assertNotIn('Amlodipine', ' '.join(logs.output))

    def test_fallback_model_on_unavailable_main_model(self):
        from apps.prescriptions.models import Prescription
        with FakeGemini(api_error(404), response(RX, model='gemini-test-fallback')) as fake:
            self.scan_rx(ai_consent='on')
        self.assertEqual([c['kwargs']['model'] for c in fake.calls], ['gemini-test-main', 'gemini-test-fallback'])
        self.assertEqual(Prescription.objects.get().recognition_provider, 'gemini:gemini-test-fallback')

    @override_settings(AI_DOCUMENT_REQUESTS_PER_HOUR=2)
    def test_hourly_document_limit(self):
        from apps.prescriptions.models import Prescription
        with FakeGemini(response(RX)) as fake:
            for _ in range(3):
                self.scan_rx(ai_consent='on')
        self.assertEqual(len(fake.calls), 2)
        last = Prescription.objects.order_by('-pk').first()
        self.assertEqual(last.recognition_status, 'failed')
        self.assertIn('AI limit reached', last.recognition_message)

    def test_local_ocr_unchanged(self):
        from apps.prescriptions.models import Prescription
        with FakeGemini(response(RX)) as fake:
            self.client.post(reverse('prescriptions:scan'), {
                'document': SimpleUploadedFile('rx.png', png(), content_type='image/png'), 'method': 'local'})
        self.assertEqual(fake.calls, [])                          # local OCR never calls the AI provider
        self.assertEqual(Prescription.objects.get().source, 'local_ocr')


@override_settings(**GEMINI_ON)
class AssistantTests(TestCase):
    def setUp(self):
        self.user = make_user('assist@example.test')
        self.conv = assistant.create_conversation(self.user, self.user)

    def answer(self):
        return {'answer': 'Synthetic explanation.', 'summary': 'Short.', 'safety_guidance': '', 'source_refs': [],
                'limitations': [], 'doctor_questions': ['Synthetic question?'], 'module_links': [], 'specialties': []}

    def test_assistant_answer_via_gemini_with_timeout_and_usage(self):
        from apps.ai_assistant.models import AIRequestMetadata
        with FakeGemini(response(self.answer())) as fake:
            created = assistant.send_message(self.conv, self.user, 'What does HbA1c mean?', {}, consent=True)
        self.assertEqual(created[-1].role, 'assistant')
        call = fake.calls[0]
        self.assertEqual(call['client'].timeout, settings.AI_ASSISTANT_TIMEOUT_SECONDS)
        self.assertIn('records', call['gemini'][1][-1].parts[0].text)
        meta = AIRequestMetadata.objects.get()
        self.assertEqual((meta.input_tokens, meta.output_tokens), (120, 45))

    def test_assistant_requires_consent_and_urgent_guidance_when_gemini_fails(self):
        from apps.ai_assistant.services import safety
        from apps.ai_assistant.services.claude_client import AIConsentRequired
        with FakeGemini(api_error(503)) as fake:
            with self.assertRaises(AIConsentRequired):
                assistant.send_message(self.conv, self.user, 'What does LDL mean?', {}, consent=False)
            self.assertEqual(fake.calls, [])                      # nothing sent without consent
            created = assistant.send_message(self.conv, self.user, 'I have crushing chest pain and cannot breathe',
                                             {}, consent=True)
        # Urgent guidance comes from the deterministic safety layer even when Gemini is unavailable.
        self.assertTrue(any(safety.URGENT_GUIDANCE in m.data.get('urgent', []) for m in created if m.role == 'app'))
        self.assertFalse(any(m.role == 'assistant' for m in created))

    def test_invalid_answer_is_rejected(self):
        bad = self.answer()
        bad['diagnosis'] = 'invented field'                       # unknown field → strict validation rejects it
        with FakeGemini(response(bad)):
            created = assistant.send_message(self.conv, self.user, 'What does LDL mean?', {}, consent=True)
        self.assertFalse(any(m.role == 'assistant' for m in created))
