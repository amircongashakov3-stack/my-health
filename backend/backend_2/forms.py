"""Формы аккаунта: регистрация, вход, профиль, пароли. StilFormyMixin используют все формы проекта."""

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, PasswordResetForm, SetPasswordForm
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.translation import gettext, gettext_lazy

from apps.accounts.models import TIMEZONE_CHOICES, City, Country
from apps.accounts.validators import (sanitize_avatar, validate_avatar, validate_birth_date,
                                      validate_city_matches_country, validate_timezone)

Polzovatel = get_user_model()


class StilFormyMixin:
    """Добавляет CSS-классы MY HEALTH всем полям формы."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for pole in self.fields.values():
            vidzhet = pole.widget
            if isinstance(vidzhet, forms.CheckboxInput):
                klass = 'checkbox'
            elif isinstance(vidzhet, forms.Select):
                klass = 'input input--select'
            elif isinstance(vidzhet, forms.FileInput):
                klass = 'input input--file'
            else:
                klass = 'input'
            vidzhet.attrs['class'] = (vidzhet.attrs.get('class', '') + ' ' + klass).strip()


class FormaRegistracii(StilFormyMixin, forms.ModelForm):
    password1 = forms.CharField(
        label=gettext_lazy('Password'), strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text=gettext_lazy('At least 10 characters. Avoid common or fully numeric passwords.'),
    )
    password2 = forms.CharField(
        label=gettext_lazy('Confirm password'), strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )

    class Meta:
        model = Polzovatel
        fields = ('first_name', 'last_name', 'email')
        widgets = {
            'first_name': forms.TextInput(attrs={'autocomplete': 'given-name'}),
            'last_name': forms.TextInput(attrs={'autocomplete': 'family-name'}),
            'email': forms.EmailInput(attrs={'autocomplete': 'email'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nazvanie in ('first_name', 'last_name', 'email'):
            self.fields[nazvanie].required = True

    def clean_email(self):
        pochta = self.cleaned_data['email'].strip().lower()
        if pochta.endswith('@family-profile.myhealth.invalid'):
            raise ValidationError(gettext('Enter your own email address.'))
        if Polzovatel.objects.filter(email__iexact=pochta).exists():
            raise ValidationError(gettext('An account with this email already exists. '
                                          'Try signing in or resetting your password.'))
        return pochta

    def clean(self):
        dannye = super().clean()
        parol1, parol2 = dannye.get('password1'), dannye.get('password2')
        if parol1 and parol2 and parol1 != parol2:
            self.add_error('password2', gettext('The two passwords do not match.'))
        if parol1:
            kandidat = Polzovatel(email=dannye.get('email', ''), first_name=dannye.get('first_name', ''),
                                  last_name=dannye.get('last_name', ''))
            try:
                password_validation.validate_password(parol1, kandidat)
            except ValidationError as oshibka:
                self.add_error('password1', oshibka)
        return dannye

    def save(self, commit=True):
        from apps.core.i18n import current_language
        polzovatel = super().save(commit=False)
        polzovatel.set_password(self.cleaned_data['password1'])
        polzovatel.language = current_language()
        if commit:
            polzovatel.save()
        return polzovatel


class FormaVhoda(StilFormyMixin, AuthenticationForm):
    username = forms.EmailField(
        label=gettext_lazy('Email'),
        widget=forms.EmailInput(attrs={'autofocus': True, 'autocomplete': 'email'}),
    )
    remember_me = forms.BooleanField(label=gettext_lazy('Keep me signed in for 2 weeks'), required=False)

    error_messages = {
        'invalid_login': gettext_lazy('Incorrect email or password.'),
        'inactive': gettext_lazy('This account is inactive.'),
    }

    def clean_username(self):
        return self.cleaned_data['username'].strip().lower()

    def clean(self):
        """Защита от подбора пароля проверяется ДО пароля; сообщение одинаковое для любого e-mail."""
        from apps.accounts.throttle import login_blocked
        if login_blocked(self.request, self.cleaned_data.get('username')):
            raise forms.ValidationError(gettext('Too many sign-in attempts. Please wait 15 minutes and try again.'),
                                        code='throttled')
        return super().clean()


class FormaSbrosaParolya(StilFormyMixin, PasswordResetForm):
    pass


class FormaNovogoParolya(StilFormyMixin, SetPasswordForm):
    pass


class FormaSmenyParolya(StilFormyMixin, PasswordChangeForm):
    pass


class VyborGoroda(forms.Select):
    """Список городов: у каждого варианта есть страна и часовой пояс (фильтр по стране без запроса)."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        variant = super().create_option(name, value, label, selected, index, subindex, attrs)
        gorod = getattr(value, 'instance', None)
        if gorod is not None:
            variant['attrs']['data-country'] = gorod.country_id
            variant['attrs']['data-tz'] = gorod.timezone
            variant['label'] = gorod.name
        return variant


class FormaProfilya(StilFormyMixin, forms.ModelForm):
    timezone = forms.ChoiceField(choices=TIMEZONE_CHOICES, label=gettext_lazy('Time zone'),
                                 validators=[validate_timezone])
    birth_date = forms.DateField(
        required=False, label=gettext_lazy('Date of birth'), validators=[validate_birth_date],
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    avatar = forms.ImageField(
        required=False, label=gettext_lazy('Profile photo'), validators=[validate_avatar],
        widget=forms.ClearableFileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}),
        help_text=gettext_lazy('JPG, PNG or WebP, up to 2 MB.'),
    )

    class Meta:
        model = Polzovatel
        fields = ('first_name', 'last_name', 'birth_date', 'country', 'city', 'language', 'timezone', 'avatar')
        widgets = {'city': VyborGoroda}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        obekt = getattr(self, 'instance', None)
        self.fields['country'].queryset = Country.objects.filter(
            Q(is_active=True) | Q(pk=getattr(obekt, 'country_id', None) or 0))
        self.fields['country'].empty_label = gettext('Select country')
        self.fields['city'].queryset = City.objects.select_related('country').filter(
            Q(is_active=True, country__is_active=True) | Q(pk=getattr(obekt, 'city_id', None) or 0))
        self.fields['city'].empty_label = gettext('Select city')
        self.fields['city'].help_text = gettext('Pharmacy Finder shows pharmacies only in this city.')
        self.fields['language'].choices = list(settings.LANGUAGES)
        self.fields['language'].help_text = gettext('The language of the interface. Your medical records are '
                                                    'never translated.')

    def clean_avatar(self):
        foto = self.cleaned_data.get('avatar')
        if foto and hasattr(foto, 'read') and foto is not getattr(self.instance, 'avatar', None):
            return sanitize_avatar(foto)
        return foto

    def clean(self):
        dannye = super().clean()
        try:
            validate_city_matches_country(dannye.get('country'), dannye.get('city'))
        except ValidationError as oshibka:
            for pole, soobsheniya in oshibka.message_dict.items():
                self.add_error(pole, soobsheniya)
        return dannye


class FormaKoda(StilFormyMixin, forms.Form):
    kod = forms.CharField(
        label=gettext_lazy('Code from the email'), min_length=6, max_length=6,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'one-time-code', 'autofocus': True,
                                      'pattern': '[0-9]{6}'}),
    )

    def clean_kod(self):
        kod = self.cleaned_data['kod'].strip()
        if not kod.isdigit():
            raise ValidationError(gettext('Enter the 6 digits from the email.'))
        return kod


class FormaSbrosaPoKodu(StilFormyMixin, forms.Form):
    email = forms.EmailField(label=gettext_lazy('Email'), widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    kod = forms.CharField(label=gettext_lazy('Code from the email'), min_length=6, max_length=6,
                          widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'one-time-code',
                                                        'pattern': '[0-9]{6}'}))
    new_password1 = forms.CharField(label=gettext_lazy('New password'), strip=False,
                                    widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    new_password2 = forms.CharField(label=gettext_lazy('Confirm new password'), strip=False,
                                    widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()

    def clean(self):
        dannye = super().clean()
        parol1, parol2 = dannye.get('new_password1'), dannye.get('new_password2')
        if parol1 and parol2 and parol1 != parol2:
            self.add_error('new_password2', gettext('The two passwords do not match.'))
        return dannye
