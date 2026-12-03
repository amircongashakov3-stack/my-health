"""Регистрация, вход (с MFA и ограничением попыток), выход, сброс пароля, профиль и настройки."""

import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext
from django.views.generic import FormView, UpdateView

from apps.accounts import mfa
from apps.core.audit import log_action
from apps.core.models import AuditLog

from .forms import (FormaNovogoParolya, FormaProfilya, FormaRegistracii, FormaSbrosaParolya, FormaSmenyParolya,
                    FormaVhoda)


class Registraciya(FormView):
    template_name = 'accounts/register.html'
    form_class = FormaRegistracii
    success_url = reverse_lazy('core:dashboard')

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(settings.LOGIN_REDIRECT_URL)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        polzovatel = form.save()
        log_action(AuditLog.Action.REGISTER, request=self.request, user=polzovatel, source='web')
        login(self.request, polzovatel, backend='django.contrib.auth.backends.ModelBackend')
        messages.success(self.request, gettext('Welcome to MY HEALTH, {first_name}! Your account has been created.')
                         .format(first_name=polzovatel.first_name))
        return super().form_valid(form)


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
        polzovateli = list(form.get_users(form.cleaned_data['email']))
        if polzovateli:
            for polzovatel in polzovateli:
                log_action(AuditLog.Action.PASSWORD_RESET_REQUEST, request=self.request, user=polzovatel)
        else:
            log_action(AuditLog.Action.PASSWORD_RESET_REQUEST, request=self.request, matched_account=False)
        return super().form_valid(form)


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
