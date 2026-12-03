"""Регистрация, вход (с MFA и ограничением попыток), выход, сброс пароля, профиль и настройки."""

import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, password_validation
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext
from django.views.generic import FormView, UpdateView

from apps.accounts import mfa
from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import email_kody
from .forms import (FormaKoda, FormaNovogoParolya, FormaProfilya, FormaRegistracii, FormaSbrosaParolya,
                    FormaSbrosaPoKodu, FormaSmenyParolya, FormaVhoda)
from .models import KodPodtverzhdeniya

KLYUCH_REGISTRACII = 'registraciya_ozhidaet'
ZHIZN_REGISTRACII = 30 * 60


class Registraciya(FormView):
    """Шаг 1: проверяем форму, сохраняем данные в сессии (пароль — только хэш) и отправляем код на e-mail.
    Аккаунт создаётся только после верного кода (шаг 2)."""

    template_name = 'accounts/register.html'
    form_class = FormaRegistracii

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(settings.LOGIN_REDIRECT_URL)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        from apps.core.i18n import current_language
        dannye = form.cleaned_data
        try:
            email_kody.otpravit_kod_registracii(dannye['email'], dannye['first_name'])
        except email_kody.OshibkaKoda as oshibka:
            form.add_error(None, str(oshibka))
            return self.form_invalid(form)
        self.request.session[KLYUCH_REGISTRACII] = {
            'email': dannye['email'], 'first_name': dannye['first_name'], 'last_name': dannye['last_name'],
            'parol_hash': make_password(dannye['password1']), 'language': current_language(), 'ts': int(time.time())}
        return redirect('accounts:register_verify')


class PodtverzhdenieRegistracii(FormView):
    """Шаг 2: верный код → создаём аккаунт, входим, очищаем сессию."""

    template_name = 'accounts/register_verify.html'
    form_class = FormaKoda

    def dispatch(self, request, *args, **kwargs):
        self.ozhidaet = request.session.get(KLYUCH_REGISTRACII)
        if not self.ozhidaet or time.time() - self.ozhidaet.get('ts', 0) > ZHIZN_REGISTRACII:
            request.session.pop(KLYUCH_REGISTRACII, None)
            messages.info(request, gettext('Please fill in the registration form again.'))
            return redirect('accounts:register')
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        kontekst = super().get_context_data(**kwargs)
        kontekst['email'] = self.ozhidaet['email']
        kontekst['konsol'] = settings.EMAIL_BACKEND.endswith('console.EmailBackend')
        return kontekst

    def post(self, request, *args, **kwargs):
        if 'otpravit_snova' in request.POST:
            try:
                email_kody.otpravit_kod_registracii(self.ozhidaet['email'], self.ozhidaet['first_name'])
                messages.success(request, gettext('A new code has been sent.'))
            except email_kody.OshibkaKoda as oshibka:
                messages.error(request, str(oshibka))
            return redirect('accounts:register_verify')
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        dannye = self.ozhidaet
        try:
            email_kody.proverit_kod(dannye['email'], KodPodtverzhdeniya.Cel.REGISTRACIYA, form.cleaned_data['kod'])
        except email_kody.OshibkaKoda as oshibka:
            form.add_error('kod', str(oshibka))
            return self.form_invalid(form)
        Polzovatel = get_user_model()
        if Polzovatel.objects.filter(email__iexact=dannye['email']).exists():
            self.request.session.pop(KLYUCH_REGISTRACII, None)
            messages.error(self.request, gettext('An account with this email already exists. '
                                                 'Try signing in or resetting your password.'))
            return redirect('accounts:login')
        polzovatel = Polzovatel(email=dannye['email'], first_name=dannye['first_name'], last_name=dannye['last_name'],
                                language=dannye['language'])
        polzovatel.password = dannye['parol_hash']
        polzovatel.save()
        self.request.session.pop(KLYUCH_REGISTRACII, None)
        log_action(AuditLog.Action.REGISTER, request=self.request, user=polzovatel, source='web', email_confirmed=True)
        login(self.request, polzovatel, backend='django.contrib.auth.backends.ModelBackend')
        messages.success(self.request, gettext('Welcome to MY HEALTH, {first_name}! Your account has been created.')
                         .format(first_name=polzovatel.first_name))
        return redirect('core:dashboard')


class VhodPolzovatelya(auth_views.LoginView):
    template_name = 'accounts/login.html'
    form_class = FormaVhoda
    redirect_authenticated_user = True

    def form_valid(self, form):
        polzovatel = form.get_user()
        if mfa.has_mfa(polzovatel):
            self.request.session.cycle_key()
            self.request.session[mfa.SESSION_PENDING] = {
                'uid': polzovatel.pk, 'remember': bool(form.cleaned_data.get('remember_me')),
                'next': self.get_success_url(), 'ts': int(time.time()),
                'hash': polzovatel.get_session_auth_hash()}
            return redirect('accounts:mfa_verify')
        otvet = super().form_valid(form)
        if not form.cleaned_data.get('remember_me'):
            self.request.session.set_expiry(0)
        return otvet


class VyhodPolzovatelya(auth_views.LogoutView):
    """Выход только через POST (GET-выход можно подделать с чужого сайта)."""

    def post(self, request, *args, **kwargs):
        otvet = super().post(request, *args, **kwargs)
        messages.info(request, gettext('You have been signed out.'))
        return otvet


class ZaprosSbrosaParolya(auth_views.PasswordResetView):
    template_name = 'accounts/password_reset_form.html'
    email_template_name = 'accounts/email/password_reset_email.txt'
    subject_template_name = 'accounts/email/password_reset_subject.txt'
    form_class = FormaSbrosaParolya
    success_url = reverse_lazy('accounts:password_reset_done')

    def form_valid(self, form):
        """Ответ одинаковый, есть такой e-mail или нет; в аудит e-mail не пишется."""
        pochta = form.cleaned_data['email'].strip().lower()
        polzovateli = list(form.get_users(pochta))
        self.request.session['sbros_email'] = pochta
        if polzovateli:
            for polzovatel in polzovateli:
                log_action(AuditLog.Action.PASSWORD_RESET_REQUEST, request=self.request, user=polzovatel)
            try:
                email_kody.proverit_limity(pochta, KodPodtverzhdeniya.Cel.SBROS_PAROLYA)
            except email_kody.OshibkaKoda:
                return redirect(self.success_url)
            self.extra_email_context = {'kod': email_kody.novyy_kod(pochta, KodPodtverzhdeniya.Cel.SBROS_PAROLYA)}
        else:
            log_action(AuditLog.Action.PASSWORD_RESET_REQUEST, request=self.request, matched_account=False)
        return super().form_valid(form)


class SbrosParolyaPoKodu(FormView):
    """Сброс пароля кодом из письма: e-mail + код + новый пароль."""

    template_name = 'accounts/password_reset_code.html'
    form_class = FormaSbrosaPoKodu

    def get_initial(self):
        return {'email': self.request.session.get('sbros_email', '')}

    def form_valid(self, form):
        dannye = form.cleaned_data
        oshibka_koda = gettext('Wrong or expired code. Request a new code.')
        polzovatel = get_user_model().objects.filter(email__iexact=dannye['email'], is_active=True,
                                                     is_family_profile=False).first()
        if polzovatel is None:
            form.add_error('kod', oshibka_koda)
            return self.form_invalid(form)
        try:
            email_kody.proverit_kod(dannye['email'], KodPodtverzhdeniya.Cel.SBROS_PAROLYA, dannye['kod'])
        except email_kody.OshibkaKoda as oshibka:
            form.add_error('kod', str(oshibka))
            return self.form_invalid(form)
        try:
            password_validation.validate_password(dannye['new_password1'], polzovatel)
        except ValidationError as oshibka:
            form.add_error('new_password1', oshibka)
            return self.form_invalid(form)
        polzovatel.set_password(dannye['new_password1'])
        polzovatel.save()
        self.request.session.pop('sbros_email', None)
        log_action(AuditLog.Action.PASSWORD_RESET_COMPLETE, request=self.request, user=polzovatel, method='code')
        return redirect('accounts:password_reset_complete')


class SbrosParolyaOtpravlen(auth_views.PasswordResetDoneView):
    template_name = 'accounts/password_reset_done.html'


class NovyParol(auth_views.PasswordResetConfirmView):
    template_name = 'accounts/password_reset_confirm.html'
    form_class = FormaNovogoParolya
    success_url = reverse_lazy('accounts:password_reset_complete')

    def form_valid(self, form):
        otvet = super().form_valid(form)
        log_action(AuditLog.Action.PASSWORD_RESET_COMPLETE, request=self.request, user=form.user)
        return otvet


class SbrosParolyaZavershen(auth_views.PasswordResetCompleteView):
    template_name = 'accounts/password_reset_complete.html'


class ProfilPolzovatelya(LoginRequiredMixin, UpdateView):
    template_name = 'accounts/profile.html'
    form_class = FormaProfilya
    success_url = reverse_lazy('accounts:profile')

    def get_object(self, queryset=None):
        """Всегда только свой профиль: адреса для чужого профиля не существует."""
        polzovatel = self.request.user
        self._staroe_foto = polzovatel.avatar.name if polzovatel.avatar else ''
        return polzovatel

    def form_valid(self, form):
        izmeneno = list(form.changed_data)
        otvet = super().form_valid(form)
        novoe_foto = self.object.avatar.name if self.object.avatar else ''
        if self._staroe_foto and self._staroe_foto != novoe_foto:
            self.object.avatar.storage.delete(self._staroe_foto)
        if izmeneno:
            log_action(AuditLog.Action.PROFILE_UPDATE, request=self.request, user=self.object, fields=izmeneno,
                       source='web')
            messages.success(self.request, gettext('Your profile has been saved.'))
        else:
            messages.info(self.request, gettext('No changes to save.'))
        return otvet

    def form_invalid(self, form):
        messages.error(self.request, gettext('Please correct the highlighted fields.'))
        return super().form_invalid(form)


class NastroykiAkkaunta(LoginRequiredMixin, auth_views.PasswordChangeView):
    template_name = 'accounts/settings.html'
    form_class = FormaSmenyParolya
    success_url = reverse_lazy('accounts:settings')

    def get_context_data(self, **kwargs):
        kontekst = super().get_context_data(**kwargs)
        kontekst['activity'] = self.request.user.audit_logs.all()[:15]
        return kontekst

    def form_valid(self, form):
        otvet = super().form_valid(form)
        log_action(AuditLog.Action.PASSWORD_CHANGE, request=self.request, user=form.user)
        messages.success(self.request, gettext('Your password has been changed.'))
        return otvet
