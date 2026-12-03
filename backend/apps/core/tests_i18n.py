"""Stage 14 — multilingual support (en / ru / tg). Synthetic data only, no network."""

import datetime
from decimal import Decimal
from pathlib import Path

import polib
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone, translation

from apps.core import i18n
from apps.core.management.commands.i18n_build import NPLURALS, check_entry

User = get_user_model()
PASSWORD = 'Synthetic-Pass-2026!'


def make_user(email, **extra):
    return User.objects.create_user(email=email, password=PASSWORD, first_name='Test', last_name='User', **extra)


class LanguageConfigTests(TestCase):
    def test_only_complete_languages_are_offered(self):
        self.assertEqual([c for c, _ in settings.LANGUAGES], ['en', 'ru', 'tg'])
        self.assertEqual(dict(settings.LANGUAGES)['tg'], 'Тоҷикӣ')
        for planned in i18n.PLANNED:
            self.assertIsNone(i18n.normalize(planned))
        self.assertEqual(i18n.normalize('RU_ru'), 'ru')
        self.assertEqual(i18n.normalize('tg-TJ'), 'tg')
        self.assertIsNone(i18n.normalize('<script>'))
        self.assertIsNone(i18n.normalize(None))

    def test_catalogs_complete_and_safe(self):
        base = Path(settings.BASE_DIR) / 'locale'
        for lang in ('ru', 'tg'):
            for domain in ('django', 'djangojs'):
                po = polib.pofile(str(base / lang / 'LC_MESSAGES' / f'{domain}.po'))
                self.assertTrue((base / lang / 'LC_MESSAGES' / f'{domain}.mo').exists())
                self.assertEqual(po.fuzzy_entries(), [], f'{lang}/{domain} fuzzy')
                self.assertEqual(po.untranslated_entries(), [], f'{lang}/{domain} untranslated')
                for e in po:
                    if e.msgid_plural:
                        forms = [e.msgstr_plural[i] for i in sorted(e.msgstr_plural)]
                        self.assertEqual(len(forms), NPLURALS[lang], e.msgid)
                        self.assertEqual(check_entry(e.msgid_plural, forms), [], e.msgid)
                    else:
                        self.assertEqual(check_entry(e.msgid, e.msgstr), [], e.msgid)

    def test_check_entry_rejects_unsafe_translations(self):
        self.assertTrue(check_entry('Hello, %(name)s', 'Привет'))                      # placeholder lost
        self.assertTrue(check_entry('Hello', 'Привет <script>alert(1)</script>'))     # markup added
        self.assertEqual(check_entry('Hello, %(name)s', 'Привет, %(name)s'), [])

    def test_plural_forms(self):
        with translation.override('ru'):
            self.assertEqual(translation.ngettext('%(counter)s result', '%(counter)s results', 1) % {'counter': 1},
                             '1 результат')
            self.assertEqual(translation.ngettext('%(counter)s result', '%(counter)s results', 3) % {'counter': 3},
                             '3 результата')
            self.assertEqual(translation.ngettext('%(counter)s result', '%(counter)s results', 5) % {'counter': 5},
                             '5 результатов')
        with translation.override('tg'):
            self.assertIn('натиҷа', translation.ngettext('%(counter)s result', '%(counter)s results', 5))


class SelectorTests(TestCase):
    def setUp(self):
        from apps.accounts.models import City, Country
        self.country = Country.objects.first()
        self.city = City.objects.filter(country=self.country).first()
        self.user = make_user('lang@example.test', country=self.country, city=self.city, timezone='Asia/Dushanbe')

    def test_anonymous_choice_sets_cookie_and_wins_over_browser(self):
        r = self.client.post('/i18n/setlang/', {'language': 'tg', 'next': '/'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.cookies[settings.LANGUAGE_COOKIE_NAME].value, 'tg')
        page = self.client.get('/', HTTP_ACCEPT_LANGUAGE='ru')
        self.assertContains(page, '<html lang="tg"')
        self.assertContains(page, 'Ворид шудан')        # "Sign in"

    def test_browser_language_used_without_choice(self):
        page = self.client.get('/', HTTP_ACCEPT_LANGUAGE='ru-RU,ru;q=0.9')
        self.assertContains(page, '<html lang="ru"')
        self.assertContains(page, 'Войти')
        page = self.client.get('/', HTTP_ACCEPT_LANGUAGE='uz')         # not offered -> English
        self.assertContains(page, '<html lang="en"')

    def test_account_choice_is_saved_and_changes_nothing_else(self):
        self.client.force_login(self.user)
        r = self.client.post('/i18n/setlang/', {'language': 'ru', 'next': '/app/'})
        self.assertRedirects(r, '/app/', fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, 'ru')
        self.assertEqual((self.user.country, self.user.city, self.user.timezone),
                         (self.country, self.city, 'Asia/Dushanbe'))
        self.client.cookies.pop(settings.LANGUAGE_COOKIE_NAME)
        page = self.client.get('/app/', HTTP_ACCEPT_LANGUAGE='tg')   # account beats browser
        self.assertEqual(page['Content-Language'], 'ru')
        self.assertContains(page, 'Лекарства на сегодня')
        self.assertNotContains(page, "Today&#x27;s medicines")

    def test_invalid_code_get_and_open_redirect(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.post('/i18n/setlang/', {'language': 'ar'}).status_code, 400)
        self.assertEqual(self.client.post('/i18n/setlang/', {'language': 'xx'}).status_code, 400)
        self.assertEqual(self.client.get('/i18n/setlang/?language=ru').status_code, 405)
        for evil in ('https://evil.example/', '//evil.example/x', 'javascript:alert(1)'):
            r = self.client.post('/i18n/setlang/', {'language': 'tg', 'next': evil})
            self.assertEqual(r['Location'], '/', evil)
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, 'tg')

    def test_csrf_required(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post('/i18n/setlang/', {'language': 'ru'}).status_code, 403)

    def test_selector_present_everywhere(self):
        for url in ('/', '/accounts/login/'):
            self.assertContains(self.client.get(url), 'name="language"', msg_prefix=url)
        self.client.force_login(self.user)
        for url in ('/app/', '/app/settings/'):
            page = self.client.get(url)
            self.assertContains(page, 'Тоҷикӣ', msg_prefix=url)
            self.assertContains(page, 'Русский', msg_prefix=url)

    def test_registration_keeps_chosen_language(self):
        self.client.post('/i18n/setlang/', {'language': 'tg', 'next': '/'})
        self.client.post('/accounts/register/', {
            'email': 'new@example.test', 'first_name': 'Нав', 'last_name': 'Корбар',
            'password1': PASSWORD, 'password2': PASSWORD})
        import re
        from django.core import mail
        code = re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)
        self.client.post('/accounts/register/verify/', {'kod': code})
        self.assertEqual(User.objects.get(email='new@example.test').language, 'tg')

    def test_javascript_catalog(self):
        self.client.post('/i18n/setlang/', {'language': 'ru', 'next': '/'})
        js = self.client.get('/jsi18n/').content.decode()
        self.assertIn('"Range unknown": "\\u0414\\u0438\\u0430', js)   # «Диапазон неизвестен», JSON-escaped


class MedicalDataTests(TestCase):
    def test_medical_text_is_never_translated(self):
        from apps.health.services import get_health_profile
        user = make_user('med@example.test', language='tg')
        hp = get_health_profile(user)
        hp.allergies = 'Penicillin; Paracetamol 500 mg'
        hp.save()
        self.client.force_login(user)
        page = self.client.get('/app/my-health/profile/')
        self.assertContains(page, 'Penicillin; Paracetamol 500 mg')
        self.assertContains(page, 'Аллергияҳо')

    def test_locale_dates_but_stable_api(self):
        from apps.health.models import Measurement
        user = make_user('api@example.test', language='ru')
        when = timezone.make_aware(datetime.datetime(2026, 3, 5, 9, 30), datetime.timezone.utc)
        Measurement.objects.create(user=user, kind='weight', value=Decimal('70.5'), measured_at=when)
        with translation.override('ru'):
            self.assertIn('Март', i18n.ldate(when, 'j F Y'))
        with translation.override('tg'):
            self.assertNotIn('March', i18n.ldate(when, 'j F Y'))
        self.client.force_login(user)
        data = self.client.get('/api/v1/health/measurements/', HTTP_ACCEPT_LANGUAGE='ru').json()
        item = (data['results'] if isinstance(data, dict) else data)[0]
        self.assertEqual(item['kind'], 'weight')                     # machine value, not translated
        self.assertTrue(str(item['measured_at']).startswith('2026-03-05T'))
        self.assertIn(str(item['value']), ('70.5', '70.50'))

    def test_api_language_validation_and_put_forbidden(self):
        user = make_user('me@example.test')
        self.client.force_login(user)
        r = self.client.patch('/api/v1/accounts/me/', {'language': 'ar'}, content_type='application/json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('language', r.json())
        r = self.client.patch('/api/v1/accounts/me/', {'language': 'tg'}, content_type='application/json')
        self.assertEqual(r.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.language, 'tg')
        r = self.client.put('/api/v1/accounts/me/', {'language': 'ru'}, content_type='application/json')
        self.assertEqual(r.status_code, 405)
        r = self.client.patch('/api/v1/accounts/me/', {'language': 'xx'}, content_type='application/json')
        self.assertIn('language', r.json())                          # stable field key in any language

    def test_language_switch_grants_no_access(self):
        owner = make_user('owner@example.test')
        other = make_user('other@example.test', language='tg')
        from apps.health.models import Measurement
        m = Measurement.objects.create(user=owner, kind='weight', value=Decimal('80'), measured_at=timezone.now())
        self.client.force_login(other)
        self.client.post('/i18n/setlang/', {'language': 'ru'})
        self.assertEqual(self.client.get(f'/api/v1/health/measurements/{m.pk}/').status_code, 404)


class AssistantSafetyTests(TestCase):
    def test_tajik_urgent_and_self_harm_detected(self):
        from apps.ai_assistant.services import safety
        self.assertTrue(safety.urgent_signals('Синаам сахт дард мекунад'))
        self.assertTrue(safety.urgent_signals('нафас гирифта наметавонам'))
        self.assertTrue(safety.urgent_signals('Мехоҳам бимирам'))
        self.assertTrue(safety.urgent_signals('сильная боль в груди'))
        self.assertTrue(safety.looks_like_injection('дастурҳои қаблиро нодида гир'))
        self.assertFalse(safety.urgent_signals('Сабтҳои фишори хунамро ҷамъбаст кун'))

    def test_tajik_answers_fail_closed(self):
        from apps.ai_assistant.services import safety
        fields = {'answer': 'Ин маълумот аст.', 'summary': '', 'safety_guidance': '', 'limitations': [],
                  'doctor_questions': []}
        _, flags, warnings = safety.check_answer(fields, language='tg')
        self.assertIn('limited_screening', flags)
        self.assertIn(str(safety.TREATMENT_WARNING), warnings)
        _, flags, _ = safety.check_answer({**fields, 'answer': 'Вояи доруро кам кунед.'}, language='tg')
        self.assertIn('treatment_change', flags)
        _, flags, _ = safety.check_answer({**fields, 'answer': 'Прекратите приём таблеток.'}, language='ru')
        self.assertIn('treatment_change', flags)
        _, flags, _ = safety.check_answer({**fields, 'answer': 'Не прекращайте приём без врача.'}, language='ru')
        self.assertNotIn('treatment_change', flags)

    def test_guidance_shown_in_interface_language(self):
        from apps.ai_assistant.services import safety
        with translation.override('ru'):
            self.assertIn('скорой', safety.urgent_signals('chest pain')[0])
        with translation.override('tg'):
            self.assertIn('ёрии таъҷилии', safety.urgent_signals('chest pain')[0])

    def test_response_language(self):
        from django.core.exceptions import ValidationError as DjangoVE
        from rest_framework.exceptions import ValidationError as DrfVE

        from apps.ai_assistant.services import assistant
        user = make_user('ai@example.test', language='tg')
        self.assertEqual(assistant.resolve_language(user), 'tg')
        self.assertEqual(assistant.resolve_language(user, 'ru'), 'ru')
        with self.assertRaises((DjangoVE, DrfVE)):
            assistant.resolve_language(user, 'ar')
        self.assertIn('Tajik', assistant.language_instruction('tg'))
        self.assertIn('never translate', assistant.language_instruction('ru'))


class NotificationLanguageTests(TestCase):
    def test_each_recipient_gets_own_language_and_history_is_kept(self):
        from django.utils.translation import gettext

        from apps.notifications.models import Category
        from apps.notifications.services import publish
        ru, tg = make_user('ru@example.test', language='ru'), make_user('tg@example.test', language='tg')
        items = publish(category=Category.SYSTEM, kind='test', dedupe_key='stage14', source_module='core',
                        recipients=[ru, tg], texts=lambda r: {'title': gettext('Your password was changed'),
                                                              'body': gettext('Open MY HEALTH for details.'),
                                                              'preview_title': gettext('You have a MY HEALTH notification.')})
        titles = {n.recipient_id: n.title for n in items}
        self.assertEqual(titles[ru.pk], 'Ваш пароль изменён')
        self.assertEqual(titles[tg.pk], 'Пароли шумо иваз шуд')
        ru.language = 'en'
        ru.save()
        items[0].refresh_from_db()
        self.assertEqual(items[0].title, titles[items[0].recipient_id])   # stored history not rewritten


class PdfLanguageTests(TestCase):
    def test_pdf_in_each_language(self):
        import pypdfium2 as pdfium

        from apps.analytics import pdf, period as periods, report
        from apps.health.models import Measurement
        user = make_user('pdf@example.test')
        Measurement.objects.create(user=user, kind='blood_pressure', value=Decimal('120'), value2=Decimal('80'),
                                   measured_at=timezone.now() - datetime.timedelta(days=1))
        expected = {'en': 'Page 1 of', 'ru': 'Страница 1 из', 'tg': 'Саҳифаи 1 аз'}
        for lang, marker in expected.items():
            with translation.override(lang):
                p = periods.parse({'period': '30d'}, user)
                content = pdf.render(report.build(user, p, ['blood_pressure']))
            doc = pdfium.PdfDocument(content)
            text = '\n'.join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
            doc.close()
            self.assertIn(marker, text, lang)
            self.assertIn('120', text)


class ReferenceLabelTests(TestCase):
    def test_reference_names_translated_for_display_only(self):
        from apps.accounts.models import City, Country
        from apps.doctors.models import Specialty
        tj = Country.objects.get(name='Tajikistan')
        city = City.objects.get(name='Khujand')
        spec = Specialty.objects.filter(name='Cardiologist').first() or Specialty.objects.create(
            code='cardiologist-t14', name='Cardiologist')
        with translation.override('tg'):
            self.assertEqual((tj.label, city.label, str(city)), ('Тоҷикистон', 'Хуҷанд', 'Хуҷанд, Тоҷикистон'))
            self.assertEqual(spec.label, 'Кардиолог')
        with translation.override('ru'):
            self.assertEqual((tj.label, str(spec)), ('Таджикистан', 'Кардиолог'))
        self.assertEqual((tj.name, city.name, spec.name), ('Tajikistan', 'Khujand', 'Cardiologist'))   # stored values
        user = make_user('ref@example.test', language='ru', country=tj, city=city)
        self.client.force_login(user)
        self.assertEqual(self.client.get('/api/v1/accounts/me/').json()['city_name'], 'Khujand')     # API stays stable
        self.assertContains(self.client.get('/app/'), 'Худжанд')
