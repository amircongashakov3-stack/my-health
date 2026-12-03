"""Проверка, что проект действительно выполняет код из backend_2 (синтетические данные)."""

import datetime
from unittest import mock

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.core.exceptions import PermissionDenied
from django.db.models.signals import post_delete, pre_delete
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from apps.core.models import AuditLog
from backend_2 import authentication, middleware, signals
from backend_2.permissions import EksportZapreshen, proverit_pravo_eksporta
from backend_2.son import cbv, fbv
from backend_2.son.models import ZapisSna

Polzovatel = get_user_model()
PAROL = 'Synthetic-pass-2026!'


def sozdat_polzovatelya(pochta='b2@example.test'):
    polzovatel = Polzovatel.objects.create_user(email=pochta, password=PAROL, first_name='Test', last_name='B2')
    polzovatel.birth_date = datetime.date(2000, 1, 1)
    polzovatel.save()
    return polzovatel


def sozdat_zapis(polzovatel, dney_nazad=1, chasov=8, **ostalnoe):
    konec = (timezone.now() - datetime.timedelta(days=dney_nazad)).replace(microsecond=0)
    return ZapisSna.objects.create(user=polzovatel, sleep_start=konec - datetime.timedelta(hours=chasov),
                                   woke_at=konec, **ostalnoe)


class ProektIspolzuetBackend2Tests(TestCase):
    def test_settings_and_urls_point_to_backend_2(self):
        self.assertIn('backend_2.apps.Backend2Config', settings.INSTALLED_APPS)
        self.assertIn('backend_2.son.apps.SonConfig', settings.INSTALLED_APPS)
        for klass in ('ProverkaZdorovyaMiddleware', 'MetrikiZaprosovMiddleware', 'YazykPolzovatelyaMiddleware',
                      'ChasovoyPoyasMiddleware'):
            self.assertIn('backend_2.middleware.' + klass, settings.MIDDLEWARE)
        self.assertIs(resolve('/accounts/login/').func.view_class, authentication.VhodPolzovatelya)
        self.assertIs(resolve('/accounts/register/').func.view_class, authentication.Registraciya)
        self.assertIs(resolve('/app/profile/').func.view_class, authentication.ProfilPolzovatelya)
        self.assertIs(resolve('/app/sleep/').func, fbv.panel_sna)
        self.assertIs(resolve('/app/sleep/records/').func.view_class, cbv.SpisokZapiseySna)
        self.assertIs(resolve('/app/sleep/records/1/').func.view_class, cbv.DetaliZapisiSna)
        self.assertIs(resolve('/app/sleep/records/1/delete/').func.view_class, cbv.UdalenieZapisiSna)

    def test_signals_are_connected(self):
        self.assertIn(signals.pri_vhode, [r[1]() for r in user_logged_in.receivers])
        priemniki = [r[1]() for r in pre_delete.receivers] + [r[1]() for r in post_delete.receivers]
        for funkciya in (signals.udalit_profili_semyi, signals.udalit_foto_chlena_semyi, signals.udalit_fayl_recepta,
                         signals.udalit_fayl_analiza):
            self.assertIn(funkciya, priemniki)

    def test_login_signal_writes_audit_via_backend_2(self):
        sozdat_polzovatelya()
        with mock.patch.object(signals, 'log_action', wraps=signals.log_action) as zapis_audita:
            self.client.post(reverse('accounts:login'), {'username': 'b2@example.test', 'password': PAROL})
        zapis_audita.assert_called()
        self.assertTrue(AuditLog.objects.filter(action='login').exists())

    def test_admin_uses_backend_2_classes(self):
        from backend_2 import admin as admin_backend_2
        self.assertIsInstance(admin.site._registry[Polzovatel], admin_backend_2.AdminPolzovateley)
        self.assertIs(admin.site.has_permission, admin_backend_2.tolko_superpolzovatel)
        self.assertNotIn(ZapisSna, admin.site._registry)

    def test_middleware_runs(self):
        polzovatel = sozdat_polzovatelya()
        polzovatel.language = 'ru'
        polzovatel.save()
        self.client.force_login(polzovatel)
        do = middleware.snimok_metrik()['requests']
        otvet = self.client.get(reverse('sleep:dashboard'))
        self.assertEqual(otvet['Content-Language'], 'ru')
        self.assertGreater(middleware.snimok_metrik()['requests'], do)
        self.assertEqual(self.client.get('/healthz', HTTP_HOST='neizvestny.invalid').json(), {'status': 'ok'})


class MyagkoeUdalenieTests(TestCase):
    def setUp(self):
        self.polzovatel = sozdat_polzovatelya()
        self.client.force_login(self.polzovatel)

    def test_save_override_and_str(self):
        zapis = sozdat_zapis(self.polzovatel, chasov=7, awake_minutes=15)
        self.assertEqual(zapis.duration_minutes, 7 * 60 - 15)
        self.assertIn(str(zapis.local_date), str(zapis))

    def test_soft_delete_restore_and_hard_delete(self):
        zapis = sozdat_zapis(self.polzovatel)
        otvet = self.client.post(reverse('sleep:record_delete', args=[zapis.pk]))
        self.assertEqual(otvet.status_code, 302)
        self.assertFalse(ZapisSna.objects.filter(pk=zapis.pk).exists())
        self.assertTrue(ZapisSna.vse_zapisi.udalennye().filter(pk=zapis.pk).exists())
        self.assertContains(self.client.get(reverse('sleep:trash')), 'Restore')
        self.client.post(reverse('sleep:record_restore', args=[zapis.pk]))
        self.assertTrue(ZapisSna.objects.filter(pk=zapis.pk).exists())
        zapis.delete()
        self.assertEqual(self.client.get(reverse('sleep:record_delete_forever', args=[zapis.pk])).status_code, 200)
        self.client.post(reverse('sleep:record_delete_forever', args=[zapis.pk]))
        self.assertFalse(ZapisSna.vse_zapisi.filter(pk=zapis.pk).exists())
        self.assertEqual(list(AuditLog.objects.filter(action='sleep_record_delete').values_list('metadata__mode', flat=True)
                              .order_by('pk')), ['soft', 'hard'])

    def test_deleted_record_is_not_counted_and_allows_a_new_one(self):
        from backend_2.son import servisy
        zapis = sozdat_zapis(self.polzovatel)
        zapis.delete()
        statistika = servisy.statistika(self.polzovatel, zapis.local_date, zapis.local_date)
        self.assertEqual(statistika['recorded_days'], 0)
        sozdat_zapis(self.polzovatel)
        self.assertEqual(ZapisSna.vse_zapisi.count(), 2)

    def test_restore_refused_when_it_would_overlap(self):
        zapis = sozdat_zapis(self.polzovatel)
        zapis.delete()
        sozdat_zapis(self.polzovatel)
        self.client.post(reverse('sleep:record_restore', args=[zapis.pk]))
        self.assertTrue(ZapisSna.vse_zapisi.udalennye().filter(pk=zapis.pk).exists())

    def test_queryset_delete_is_soft_and_account_deletion_is_hard(self):
        sozdat_zapis(self.polzovatel, dney_nazad=1)
        sozdat_zapis(self.polzovatel, dney_nazad=2)
        ZapisSna.objects.polzovatelya(self.polzovatel).delete()
        self.assertEqual(ZapisSna.vse_zapisi.udalennye().count(), 2)
        self.polzovatel.delete()
        self.assertEqual(ZapisSna.vse_zapisi.count(), 0)


class CbvIPravaTests(TestCase):
    def setUp(self):
        self.vladelec = sozdat_polzovatelya('owner@example.test')
        self.chuzhoy = sozdat_polzovatelya('other@example.test')
        self.zapis = sozdat_zapis(self.vladelec, notes='Synthetic note')

    def test_detail_and_list_only_for_owner(self):
        self.client.force_login(self.vladelec)
        self.assertContains(self.client.get(reverse('sleep:record_detail', args=[self.zapis.pk])), 'Synthetic note')
        self.assertEqual(self.client.get(reverse('sleep:records')).context['paginator'].count, 1)
        self.client.force_login(self.chuzhoy)
        for imya in ('record_detail', 'record_edit', 'record_delete'):
            self.assertEqual(self.client.get(reverse('sleep:' + imya, args=[self.zapis.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('sleep:record_restore', args=[self.zapis.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('sleep:records')).status_code, 302)

    def test_viewer_cannot_delete_family_records(self):
        from apps.family import services as semya
        from apps.family.middleware import SESSION_KEY
        from apps.family.models import FamilyAccess
        chlen = semya.create_member(self.vladelec, {
            'full_name': 'Kid Synthetic', 'date_of_birth': datetime.date(2018, 5, 1), 'relationship': 'son',
            'authority_basis': 'parent_guardian', 'authority_confirmed': True, 'timezone': 'Asia/Dushanbe',
            'sex': 'male', 'blood_type': '', 'allergies': '', 'chronic_conditions': ''})
        zapis_rebenka = sozdat_zapis(chlen.profile_user)
        FamilyAccess.objects.create(member=chlen, grantee=self.chuzhoy, role='viewer', status='granted',
                                    granted_by=self.vladelec)
        self.client.force_login(self.chuzhoy)
        sessiya = self.client.session
        sessiya[SESSION_KEY] = chlen.pk
        sessiya.save()
        self.assertEqual(self.client.get(reverse('sleep:record_detail', args=[zapis_rebenka.pk])).status_code, 200)
        otvet = self.client.post(reverse('sleep:record_delete', args=[zapis_rebenka.pk]), {'_profile': chlen.pk})
        self.assertEqual(otvet.status_code, 403)
        self.assertTrue(ZapisSna.objects.filter(pk=zapis_rebenka.pk).exists())

    def test_export_permission_raises_403_type(self):
        zapros = RequestFactory().get('/')
        zapros.user = zapros.account = self.vladelec
        zapros.family_profile = mock.Mock(role='viewer', access=mock.Mock())
        with mock.patch('apps.family.services.can_export', return_value=False):
            with self.assertRaises(EksportZapreshen):
                proverit_pravo_eksporta(zapros)
        self.assertTrue(issubclass(EksportZapreshen, PermissionDenied))

    def test_managers_and_queryset(self):
        sozdat_zapis(self.vladelec, dney_nazad=3, sleep_type='nap', chasov=1)
        vyborka = ZapisSna.objects.polzovatelya(self.vladelec)
        self.assertEqual(vyborka.count(), 2)
        self.assertEqual(vyborka.dnevnoy_son().count(), 1)
        self.assertEqual(vyborka.osnovnoy_son().count(), 1)
        self.assertTrue(vyborka.peresekayutsya(self.zapis.sleep_start, self.zapis.woke_at).exists())
        self.assertEqual(vyborka.za_period(self.zapis.local_date, self.zapis.local_date).count(), 1)


class EmailKodyTests(TestCase):
    """Регистрация и сброс пароля с кодом из письма (письма уходят в locmem, наружу ничего не отправляется)."""

    def dannye(self, **izmeneniya):
        dannye = {'first_name': 'Kod', 'last_name': 'Test', 'email': 'kod@example.test',
                  'password1': PAROL, 'password2': PAROL}
        dannye.update(izmeneniya)
        return dannye

    def kod_iz_pisma(self, nomer=-1):
        import re
        from django.core import mail
        return re.search(r'\b(\d{6})\b', mail.outbox[nomer].body).group(1)

    def test_registration_needs_the_code_and_code_is_hashed(self):
        from backend_2.models import KodPodtverzhdeniya
        self.client.post(reverse('accounts:register'), self.dannye())
        kod = self.kod_iz_pisma()
        self.assertFalse(Polzovatel.objects.filter(email='kod@example.test').exists())
        self.assertNotIn(kod, KodPodtverzhdeniya.objects.get().kod_hash)
        self.assertNotIn(PAROL, str(dict(self.client.session)))
        otvet = self.client.post(reverse('accounts:register_verify'), {'kod': '000000' if kod != '000000' else '111111'})
        self.assertContains(otvet, 'Attempts left: 4')
        self.client.post(reverse('accounts:register_verify'), {'kod': kod})
        polzovatel = Polzovatel.objects.get(email='kod@example.test')
        self.assertTrue(polzovatel.check_password(PAROL))
        self.assertEqual(int(self.client.session['_auth_user_id']), polzovatel.pk)

    def test_five_wrong_codes_burn_the_code_and_resend_is_limited(self):
        from django.core import mail
        self.client.post(reverse('accounts:register'), self.dannye())
        kod = self.kod_iz_pisma()
        nevernyy = '000000' if kod != '000000' else '111111'
        for _ in range(5):
            self.client.post(reverse('accounts:register_verify'), {'kod': nevernyy})
        otvet = self.client.post(reverse('accounts:register_verify'), {'kod': kod})
        self.assertContains(otvet, 'Request a new code')
        self.assertFalse(Polzovatel.objects.filter(email='kod@example.test').exists())
        self.client.post(reverse('accounts:register_verify'), {'otpravit_snova': '1'}, follow=True)
        self.assertEqual(len(mail.outbox), 1)                     # less than a minute: no new email

    def test_expired_code_and_verify_without_session(self):
        from backend_2.models import KodPodtverzhdeniya
        self.assertRedirects(self.client.get(reverse('accounts:register_verify')), reverse('accounts:register'))
        self.client.post(reverse('accounts:register'), self.dannye())
        kod = self.kod_iz_pisma()
        KodPodtverzhdeniya.objects.update(istekaet=timezone.now() - datetime.timedelta(seconds=1))
        otvet = self.client.post(reverse('accounts:register_verify'), {'kod': kod})
        self.assertContains(otvet, 'expired')

    def test_password_reset_with_code(self):
        from django.core import mail
        polzovatel = sozdat_polzovatelya('reset@example.test')
        self.client.post(reverse('accounts:password_reset'), {'email': 'reset@example.test'})
        self.assertEqual(len(mail.outbox), 1)
        kod = self.kod_iz_pisma()
        self.assertIn('/accounts/reset/', mail.outbox[0].body)       # the link still works too
        self.assertContains(self.client.get(reverse('accounts:password_reset_code')), 'reset@example.test')
        novyy = 'Quiet-Meadow-River-77'
        otvet = self.client.post(reverse('accounts:password_reset_code'), {
            'email': 'reset@example.test', 'kod': kod, 'new_password1': novyy, 'new_password2': novyy})
        self.assertRedirects(otvet, reverse('accounts:password_reset_complete'))
        polzovatel.refresh_from_db()
        self.assertTrue(polzovatel.check_password(novyy))
        self.assertNotIn(kod, str(list(AuditLog.objects.values_list('metadata', flat=True))))
        otvet = self.client.post(reverse('accounts:password_reset_code'), {
            'email': 'reset@example.test', 'kod': kod, 'new_password1': 'Other-Pass-2026!', 'new_password2': 'Other-Pass-2026!'})
        self.assertEqual(otvet.status_code, 200)                     # a code works only once

    def test_reset_code_unknown_email_and_weak_password(self):
        from django.core import mail
        self.client.post(reverse('accounts:password_reset'), {'email': 'nobody@example.test'})
        self.assertEqual(len(mail.outbox), 0)
        otvet = self.client.post(reverse('accounts:password_reset_code'), {
            'email': 'nobody@example.test', 'kod': '123456', 'new_password1': 'Some-Pass-2026!',
            'new_password2': 'Some-Pass-2026!'})
        self.assertContains(otvet, 'Wrong or expired code')
        sozdat_polzovatelya('weak@example.test')
        self.client.post(reverse('accounts:password_reset'), {'email': 'weak@example.test'})
        otvet = self.client.post(reverse('accounts:password_reset_code'), {
            'email': 'weak@example.test', 'kod': self.kod_iz_pisma(), 'new_password1': '12345678',
            'new_password2': '12345678'})
        self.assertEqual(otvet.status_code, 200)
        self.assertTrue(Polzovatel.objects.get(email='weak@example.test').check_password(PAROL))
