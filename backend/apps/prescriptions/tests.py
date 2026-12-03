"""Stage 4 — Prescription Scanner. All documents and medicines here are
synthetic test data generated in the tests."""

import atexit
import io
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image, ImageDraw, ImageFont
from rest_framework.test import APIClient

from apps.ai_assistant.services import ocr, prescription_ai
from apps.core.models import AuditLog

from . import services
from .models import Prescription, PrescriptionDocument, PrescriptionItem
from .parser import parse_lines

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
TMP_PRIVATE = tempfile.mkdtemp(prefix='myhealth-test-private-')
atexit.register(shutil.rmtree, TMP_PRIVATE, True)  # files are not rolled back with the DB

SAMPLE_LINES = [
    ('DEMO CLINIC - TEST PRESCRIPTION', 0.99),
    ('Doctor: Dr. Test Example', 0.98),
    ('Date: 12.11.2025', 0.97),
    ('Rp: Amoxicillin 500 mg capsules', 0.96),
    ('S. 1 capsule 3 times a day for 7 days', 0.95),
    ('Rp: Ибупрофен 200 мг таблетки', 0.94),
    ('Д.С. по 1 таблетке 2 раза в день', 0.93),
]


def make_user(email='anna@example.test'):
    return User.objects.create_user(email=email, password=PASSWORD, first_name='Anna',
                                    last_name='Tester')


def png_bytes(size=(800, 600), text=None):
    image = Image.new('RGB', size, 'white')
    if text:
        draw = ImageDraw.Draw(image)
        try:
            font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf', 34)
        except OSError:
            font = ImageFont.load_default()
        y = 40
        for line in text:
            draw.text((40, y), line, fill='black', font=font)
            y += 60
    buffer = io.BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()


def pdf_bytes(pages=1):
    images = [Image.new('RGB', (600, 800), 'white') for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(buffer, 'PDF', save_all=True, append_images=images[1:])
    return buffer.getvalue()


def upload(name='rx.png', content=None, content_type='image/png'):
    return SimpleUploadedFile(name, content if content is not None else png_bytes(), content_type=content_type)


def fake_ocr(lines):
    return ocr.OCRResult(engine='test_engine', lines=[ocr.OCRLine(t, c) for t, c in lines])


class ParserTests(TestCase):
    def test_extracts_name_strength_form_and_instructions_as_written(self):
        parsed = parse_lines(SAMPLE_LINES)
        self.assertEqual(parsed.doctor_name, 'Dr. Test Example')
        self.assertEqual(parsed.issued_on, '2025-11-12')
        self.assertEqual(len(parsed.items), 2)
        amox, ibu = parsed.items
        self.assertEqual((amox.medicine_name, amox.strength, amox.form),
                         ('Amoxicillin', '500 mg', 'capsule'))
        self.assertEqual(amox.instructions, '1 capsule 3 times a day for 7 days')
        self.assertEqual((ibu.medicine_name, ibu.strength, ibu.form), ('Ибупрофен', '200 мг', 'tablet'))
        self.assertEqual(ibu.instructions, 'по 1 таблетке 2 раза в день')

    def test_never_corrects_spelling(self):
        parsed = parse_lines([('Rp: Amoxicilin 500 mg caps', 0.9)])
        self.assertEqual(parsed.items[0].medicine_name, 'Amoxicilin')  # typo kept as read

    def test_low_confidence_line_is_not_used_to_fill_fields(self):
        parsed = parse_lines([('Rp: Amoxicillin 500 mg capsules', 0.3)])
        item = parsed.items[0]
        self.assertEqual((item.medicine_name, item.strength, item.form), ('', '', ''))
        self.assertTrue(item.issues)
        self.assertEqual(item.source_text, 'Rp: Amoxicillin 500 mg capsules')

    def test_missing_name_or_strength_is_flagged_not_guessed(self):
        parsed = parse_lines([('Rp: 500 mg', 0.95), ('Rp: Vitaminum tablets', 0.95)])
        first, second = parsed.items
        self.assertEqual(first.medicine_name, '')
        self.assertIn('could not be read', ' '.join(first.issues))
        self.assertEqual(second.strength, '')
        self.assertIn('No strength', ' '.join(second.issues))

    def test_text_without_medicines_gives_no_items_and_a_warning(self):
        parsed = parse_lines([('Hello world', 0.99), ('Some unrelated text', 0.99)])
        self.assertEqual(parsed.items, [])
        self.assertTrue(parsed.warnings)


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class UploadValidationTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_PRIVATE, ignore_errors=True)

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.url = reverse('prescriptions:scan')

    def post(self, file, method='none', **extra):
        return self.client.post(self.url, {'document': file, 'method': method, **extra})

    def assert_rejected(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertIn('document', response.context['form'].errors)
        self.assertFalse(PrescriptionDocument.objects.exists())

    def test_rejects_wrong_extension(self):
        self.assert_rejected(self.post(upload('rx.exe', b'MZ' + b'0' * 300, 'application/octet-stream')))

    def test_rejects_fake_image(self):
        self.assert_rejected(self.post(upload('rx.png', b'not an image at all' * 20)))

    def test_rejects_html_disguised_as_pdf(self):
        self.assert_rejected(self.post(upload('rx.pdf', b'<html><script>alert(1)</script></html>' * 10,
                                              'application/pdf')))

    def test_rejects_extension_mismatch(self):
        self.assert_rejected(self.post(upload('rx.pdf', png_bytes(), 'application/pdf')))

    def test_rejects_tiny_image(self):
        self.assert_rejected(self.post(upload('rx.png', png_bytes((50, 50)))))

    @override_settings(PRESCRIPTION_MAX_PAGES=2)
    def test_rejects_too_many_pdf_pages(self):
        self.assert_rejected(self.post(upload('rx.pdf', pdf_bytes(3), 'application/pdf')))

    @override_settings(MAX_UPLOAD_SIZE_MB=0)
    def test_rejects_oversized_file(self):
        self.assert_rejected(self.post(upload()))

    def test_accepts_image_and_pdf_and_stores_privately(self):
        self.assertEqual(self.post(upload()).status_code, 302)
        self.assertEqual(self.post(upload('rx.pdf', pdf_bytes(2), 'application/pdf')).status_code, 302)
        docs = list(PrescriptionDocument.objects.order_by('id'))
        self.assertEqual([d.content_type for d in docs], ['image/png', 'application/pdf'])
        self.assertEqual(docs[1].pages, 2)
        for doc in docs:
            self.assertTrue(doc.file.name.startswith(f'prescriptions/{self.user.pk}/'))
            self.assertNotIn('rx', doc.file.name.split('/')[-1])  # original name not used
            self.assertTrue(doc.file.path.startswith(TMP_PRIVATE))
            with self.assertRaises(ValueError):  # private storage has no public URL
                doc.file.url


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class ScanFlowTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def scan(self, method='local', lines=SAMPLE_LINES, **extra):
        with mock.patch.object(ocr, 'recognise_document', return_value=fake_ocr(lines)):
            return self.client.post(reverse('prescriptions:scan'),
                                    {'document': upload(), 'method': method, **extra})

    def test_local_recognition_creates_unverified_draft(self):
        response = self.scan()
        rx = Prescription.objects.get(user=self.user)
        self.assertRedirects(response, reverse('prescriptions:review', args=[rx.pk]))
        self.assertEqual(rx.status, 'draft')
        self.assertEqual(rx.recognition_status, 'ok')
        self.assertEqual(rx.doctor_name, 'Dr. Test Example')
        items = list(rx.items.all())
        self.assertEqual([i.medicine_name for i in items], ['Amoxicillin', 'Ибупрофен'])
        self.assertTrue(all(i.was_recognised and not i.verified for i in items))
        self.assertIn('Amoxicillin', rx.recognised_text)
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertTrue({'prescription_upload', 'prescription_recognise'} <= actions)
        audit_text = str(list(AuditLog.objects.values_list('metadata', flat=True)))
        self.assertNotIn('Amoxicillin', audit_text)  # no medical content in the audit log

    def test_nothing_recognised_asks_user_to_enter(self):
        self.scan(lines=[('blurry text', 0.4)])
        rx = Prescription.objects.get()
        self.assertEqual(rx.recognition_status, 'nothing_found')
        self.assertEqual(rx.items.count(), 0)
        page = self.client.get(reverse('prescriptions:review', args=[rx.pk]))
        self.assertContains(page, 'No medicines could be reliably recognised')

    def test_no_text_found(self):
        self.scan(lines=[])
        self.assertEqual(Prescription.objects.get().recognition_status, 'no_text')

    @override_settings(OCR_PROVIDER='none')
    def test_local_option_rejected_when_no_engine(self):
        response = self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'local'})
        self.assertIn('method', response.context['form'].errors)
        self.assertFalse(Prescription.objects.exists())

    def test_document_only_runs_no_recognition(self):
        with mock.patch.object(ocr, 'recognise_document') as recognise:
            self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'none'})
        recognise.assert_not_called()
        rx = Prescription.objects.get()
        self.assertEqual((rx.source, rx.recognition_status), ('document_only', 'not_run'))

    def test_review_confirm_requires_every_item_checked(self):
        self.scan()
        rx = Prescription.objects.get()
        items = list(rx.items.all())

        def payload(verified, action='confirm', name0='Amoxicillin'):
            data = {'rx-doctor_name': 'Dr. Test Example', 'rx-clinic_name': '', 'rx-issued_on': '',
                    'rx-title': '', 'rx-notes': '', 'items-TOTAL_FORMS': '2', 'items-INITIAL_FORMS': '2',
                    'items-MIN_NUM_FORMS': '0', 'items-MAX_NUM_FORMS': '30', 'action': action}
            for i, item in enumerate(items):
                data.update({f'items-{i}-id': item.pk, f'items-{i}-medicine_name': name0 if i == 0 else item.medicine_name,
                             f'items-{i}-strength': item.strength, f'items-{i}-form': item.form,
                             f'items-{i}-instructions': item.instructions, f'items-{i}-quantity': '',
                             f'items-{i}-duration': ''})
                if verified[i]:
                    data[f'items-{i}-verified'] = 'on'
            return data

        url = reverse('prescriptions:review', args=[rx.pk])
        self.client.post(url, payload([True, False]))
        rx.refresh_from_db()
        self.assertEqual(rx.status, 'draft')

        self.client.post(url, payload([True, True], name0='Amoxicillin (corrected by user)'))
        rx.refresh_from_db()
        self.assertEqual(rx.status, 'confirmed')
        self.assertIsNotNone(rx.confirmed_at)
        self.assertEqual(rx.items.first().medicine_name, 'Amoxicillin (corrected by user)')
        self.assertTrue(AuditLog.objects.filter(action='prescription_confirm').exists())

        # Any later edit returns it to draft until confirmed again.
        self.client.post(url, payload([True, True], action='save', name0='Amoxicillin'))
        rx.refresh_from_db()
        self.assertEqual(rx.status, 'draft')

    def test_manual_prescription_flow(self):
        response = self.client.post(reverse('prescriptions:new'))
        rx = Prescription.objects.get()
        self.assertRedirects(response, reverse('prescriptions:review', args=[rx.pk]))
        self.assertEqual(rx.source, 'manual')
        self.assertIsNone(rx.document)
        self.assertEqual(services.confirmation_problems(rx), ['Add at least one medicine.'])
        self.assertEqual(self.client.get(reverse('prescriptions:new')).status_code, 405)

    def test_delete_removes_document_file(self):
        self.scan()
        rx = Prescription.objects.get()
        path = rx.document.file.path
        self.client.post(reverse('prescriptions:delete', args=[rx.pk]))
        self.assertFalse(Prescription.objects.exists())
        self.assertFalse(PrescriptionDocument.objects.exists())
        self.assertFalse(PrescriptionItem.objects.exists())
        import os
        self.assertFalse(os.path.exists(path))

    def test_document_and_pdf_preview_served_privately(self):
        with mock.patch.object(ocr, 'recognise_document', return_value=fake_ocr([])):
            self.client.post(reverse('prescriptions:scan'),
                             {'document': upload('rx.pdf', pdf_bytes(2), 'application/pdf'), 'method': 'none'})
        rx = Prescription.objects.get()
        original = self.client.get(reverse('prescriptions:document', args=[rx.pk]))
        self.assertEqual(original.status_code, 200)
        self.assertEqual(original['Content-Type'], 'application/pdf')
        self.assertIn('no-store', original['Cache-Control'])
        preview = self.client.get(reverse('prescriptions:document_page', args=[rx.pk, 2]))
        self.assertEqual(preview['Content-Type'], 'image/png')
        self.assertEqual(self.client.get(reverse('prescriptions:document_page', args=[rx.pk, 3])).status_code, 404)


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class IsolationTests(TestCase):
    def setUp(self):
        owner = make_user()
        self.client.force_login(owner)
        with mock.patch.object(ocr, 'recognise_document', return_value=fake_ocr(SAMPLE_LINES)):
            self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'local'})
        self.rx = Prescription.objects.get()
        self.other = make_user('other@example.test')

    def test_other_user_gets_404_everywhere(self):
        self.client.force_login(self.other)
        pk = self.rx.pk
        for name, args in [('prescriptions:review', [pk]), ('prescriptions:detail', [pk]),
                           ('prescriptions:delete', [pk]), ('prescriptions:document', [pk]),
                           ('prescriptions:document_page', [pk, 1])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404, name)
        self.assertEqual(self.client.post(reverse('prescriptions:delete', args=[pk])).status_code, 404)
        self.assertTrue(Prescription.objects.filter(pk=pk).exists())
        listing = self.client.get(reverse('prescriptions:list'))
        self.assertEqual(listing.context['drafts'] + listing.context['confirmed'], [])

    def test_anonymous_redirected_and_document_hidden(self):
        self.client.logout()
        url = reverse('prescriptions:document', args=[self.rx.pk])
        self.assertRedirects(self.client.get(url), f"{reverse('accounts:login')}?next={url}")


class FakeAnthropicResponse(SimpleNamespace):
    pass


def fake_ai_response(payload, stop_reason='end_turn'):
    import json
    return FakeAnthropicResponse(stop_reason=stop_reason, model='claude-opus-5-5',
                                 content=[SimpleNamespace(type='text', text=json.dumps(payload))])


AI_PAYLOAD = {
    'doctor_name': 'Dr. Test Example', 'clinic_name': 'Demo Clinic', 'issued_on': '2025-11-12',
    'items': [
        {'medicine_name': 'Amoxicillin', 'strength': '500 mg', 'form': 'capsule',
         'instructions': '1 capsule 3 times a day', 'quantity': None, 'duration': '7 days',
         'source_text': 'Amoxicillin 500 mg caps', 'legible': True, 'issues': []},
        {'medicine_name': None, 'strength': None, 'form': 'unknown-form',
         'instructions': None, 'quantity': None, 'duration': None,
         'source_text': 'illegible line', 'legible': False, 'issues': ['Name unreadable']},
    ],
}


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class AIRecognitionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_not_connected_by_default(self):
        self.assertFalse(prescription_ai.is_configured())
        self.assertEqual(prescription_ai.status()['message'], 'AI recognition is not connected on this server.')
        response = self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'ai',
                                                                    'ai_consent': 'on'})
        self.assertIn('method', response.context['form'].errors)
        with self.assertRaises(prescription_ai.AIUnavailable):
            prescription_ai.extract_prescription(b'x', 'image/png', consent=True)

    @override_settings(AI_PROVIDER='anthropic', AI_API_KEY='test-placeholder-not-a-real-key')
    def test_consent_is_required_before_anything_is_sent(self):
        with mock.patch.object(prescription_ai, '_client') as client:
            response = self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'ai'})
            self.assertIn('ai_consent', response.context['form'].errors)
            with self.assertRaises(prescription_ai.AIConsentRequired):
                prescription_ai.extract_prescription(b'x', 'image/png', consent=False)
        client.assert_not_called()
        self.assertFalse(Prescription.objects.exists())

    @override_settings(AI_PROVIDER='anthropic', AI_API_KEY='test-placeholder-not-a-real-key')
    def test_ai_draft_keeps_unreadable_fields_empty(self):
        with mock.patch.object(prescription_ai, '_client') as client:
            client.return_value.beta.messages.create.return_value = fake_ai_response(AI_PAYLOAD)
            self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'ai',
                                                             'ai_consent': 'on'})
        kwargs = client.return_value.beta.messages.create.call_args.kwargs
        self.assertEqual(kwargs['model'], 'claude-opus-5-5')
        self.assertEqual(kwargs['output_config']['format']['type'], 'json_schema')
        self.assertEqual(kwargs['messages'][0]['content'][0]['type'], 'image')
        self.assertIn('Never guess', kwargs['system'])

        rx = Prescription.objects.get()
        self.assertEqual((rx.source, rx.status, rx.recognition_status), ('ai', 'draft', 'ok'))
        self.assertIsNotNone(rx.ai_consent_at)
        first, second = rx.items.all()
        self.assertEqual((first.medicine_name, first.strength, first.form), ('Amoxicillin', '500 mg', 'capsule'))
        self.assertEqual((second.medicine_name, second.form), ('', ''))  # unreadable → nothing prefilled
        self.assertIn('Hard to read', second.recognition_issues[0])
        self.assertFalse(first.verified or second.verified)
        self.assertTrue(AuditLog.objects.filter(action='ai_consent').exists())

    @override_settings(AI_PROVIDER='anthropic', AI_API_KEY='test-placeholder-not-a-real-key')
    def test_refusal_or_error_falls_back_to_manual_entry(self):
        with mock.patch.object(prescription_ai, '_client') as client:
            client.return_value.beta.messages.create.return_value = fake_ai_response({}, stop_reason='refusal')
            self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'ai', 'ai_consent': 'on'})
        rx = Prescription.objects.get()
        self.assertEqual(rx.recognition_status, 'failed')
        self.assertEqual(rx.items.count(), 0)
        self.assertIn('enter the medicines yourself', rx.recognition_message)


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class PrescriptionAPITests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.other = make_user('other@example.test')
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.list_url = reverse('prescriptions_api:prescription-list')

    def test_requires_authentication(self):
        anon = APIClient()
        for url in (self.list_url, reverse('prescriptions_api:prescription-scanner')):
            self.assertIn(anon.get(url).status_code, (401, 403))
        self.assertIn(anon.post(reverse('prescriptions_api:prescription-scan'), {}).status_code, (401, 403))

    def test_scanner_status(self):
        data = self.api.get(reverse('prescriptions_api:prescription-scanner')).json()
        self.assertIn('local_ocr', data)
        self.assertFalse(data['ai']['available'])
        self.assertTrue(data['ai']['requires_consent'])
        self.assertIn('application/pdf', data['accepted_types'])

    def test_scan_edit_confirm_flow(self):
        with mock.patch.object(ocr, 'recognise_document', return_value=fake_ocr(SAMPLE_LINES)):
            response = self.api.post(reverse('prescriptions_api:prescription-scan'),
                                     {'document': upload(), 'method': 'local'}, format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body['status'], 'draft')
        self.assertEqual(len(body['items']), 2)
        self.assertTrue(body['confirmation_problems'])
        self.assertIn('/document/', body['document']['url'])
        pk = body['id']

        confirm_url = reverse('prescriptions_api:prescription-confirm', args=[pk])
        self.assertEqual(self.api.post(confirm_url).status_code, 400)

        items = [{**{k: i[k] for k in ('id', 'medicine_name', 'strength', 'form', 'instructions')},
                  'verified': True} for i in body['items']]
        patch = self.api.patch(reverse('prescriptions_api:prescription-detail', args=[pk]),
                               {'items': items, 'clinic_name': 'Demo Clinic'}, format='json')
        self.assertEqual(patch.status_code, 200, patch.content)
        confirmed = self.api.post(confirm_url)
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()['status'], 'confirmed')

        document = self.api.get(reverse('prescriptions_api:prescription-document', args=[pk]))
        self.assertEqual(document.status_code, 200)
        self.assertEqual(document['Content-Type'], 'image/png')

    def test_scan_ai_requires_consent_and_configuration(self):
        response = self.api.post(reverse('prescriptions_api:prescription-scan'),
                                 {'document': upload(), 'method': 'ai', 'ai_consent': True}, format='multipart')
        self.assertEqual(response.status_code, 400)
        with override_settings(AI_PROVIDER='anthropic', AI_API_KEY='test-placeholder-not-a-real-key'):
            response = self.api.post(reverse('prescriptions_api:prescription-scan'),
                                     {'document': upload(), 'method': 'ai'}, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('ai_consent', response.json())
        self.assertFalse(Prescription.objects.exists())

    def test_scan_rejects_bad_file(self):
        response = self.api.post(reverse('prescriptions_api:prescription-scan'),
                                 {'document': upload('x.png', b'nope' * 100), 'method': 'none'}, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('document', response.json())

    def test_manual_create_and_isolation(self):
        response = self.api.post(self.list_url, {
            'doctor_name': 'Dr. Test', 'items': [{'medicine_name': 'Testomycin', 'strength': '10 mg',
                                                  'form': 'tablet', 'verified': True}]}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        pk = response.json()['id']
        theirs = services.create_manual(self.other)
        other_item = PrescriptionItem.objects.create(prescription=theirs, medicine_name='Private')

        self.assertEqual([p['id'] for p in self.api.get(self.list_url).json()['results']], [pk])
        detail = reverse('prescriptions_api:prescription-detail', args=[theirs.pk])
        self.assertEqual(self.api.get(detail).status_code, 404)
        self.assertEqual(self.api.patch(detail, {'title': 'x'}, format='json').status_code, 404)
        self.assertEqual(self.api.delete(detail).status_code, 404)
        self.assertEqual(self.api.post(reverse('prescriptions_api:prescription-confirm', args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.api.get(reverse('prescriptions_api:prescription-document', args=[theirs.pk])).status_code, 404)

        # Another user's item id cannot be attached to my prescription.
        hijack = self.api.patch(reverse('prescriptions_api:prescription-detail', args=[pk]),
                                {'items': [{'id': other_item.pk, 'medicine_name': 'Changed'}]}, format='json')
        self.assertEqual(hijack.status_code, 400)
        other_item.refresh_from_db()
        self.assertEqual(other_item.medicine_name, 'Private')

    def test_status_filter_and_put_not_allowed(self):
        services.create_manual(self.user)
        self.assertEqual(self.api.get(self.list_url, {'status': 'confirmed'}).json()['count'], 0)
        self.assertEqual(self.api.get(self.list_url, {'status': 'draft'}).json()['count'], 1)
        self.assertEqual(self.api.get(self.list_url, {'status': 'other'}).status_code, 400)
        rx = Prescription.objects.get()
        self.assertEqual(self.api.put(reverse('prescriptions_api:prescription-detail', args=[rx.pk]), {},
                                      format='json').status_code, 405)


@unittest.skipUnless(ocr.MacVisionEngine.is_available(), 'Apple Vision is only available on macOS')
class RealLocalOCRTests(TestCase):
    """Runs the real OCR engine on a generated (synthetic) prescription image."""

    def test_reads_generated_prescription(self):
        content = png_bytes((1300, 520), [
            'TEST PRESCRIPTION (synthetic)',
            'Rp: Amoxicillin 500 mg capsules',
            'S. 1 capsule 3 times a day',
            'Rp: Paracetamol 500 mg tablets',
        ])
        result = ocr.recognise_document(content, 'image/png')
        parsed = parse_lines([(line.text, line.confidence) for line in result.lines])
        names = [item.medicine_name for item in parsed.items]
        self.assertEqual(names, ['Amoxicillin', 'Paracetamol'])
        self.assertEqual(parsed.items[0].strength, '500 mg')


@override_settings(PRIVATE_MEDIA_ROOT=TMP_PRIVATE)
class AccountDeletionTests(TestCase):
    def test_deleting_the_account_removes_document_files(self):
        import os
        user = make_user()
        self.client.force_login(user)
        self.client.post(reverse('prescriptions:scan'), {'document': upload(), 'method': 'none'})
        path = PrescriptionDocument.objects.get().file.path
        self.assertTrue(os.path.exists(path))
        user.delete()
        self.assertFalse(PrescriptionDocument.objects.exists())
        self.assertFalse(os.path.exists(path))
