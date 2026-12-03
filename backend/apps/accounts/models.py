import uuid
from pathlib import Path
from zoneinfo import available_timezones

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models
from django.utils.translation import gettext, gettext_lazy

LANGUAGE_CHOICES = [
    ('en', 'English'),
    ('ru', 'Русский'),
    ('tg', 'Тоҷикӣ'),
    ('uz', "O'zbek"),
    ('kk', 'Қазақ'),
    ('tr', 'Türkçe'),
    ('de', 'Deutsch'),
    ('ar', 'العربية'),
]

TIMEZONE_CHOICES = [(tz, tz.replace('_', ' ')) for tz in sorted(available_timezones())
                    if '/' in tz and not tz.startswith(('Etc/', 'SystemV/', 'US/'))]
TIMEZONE_CHOICES.insert(0, ('UTC', 'UTC'))


class Country(models.Model):
    """Reference list of supported countries (ISO 3166-1 alpha-2 code)."""

    code = models.CharField(max_length=2, unique=True)
    name = models.CharField(max_length=100)

    is_active = models.BooleanField(default=True, help_text=gettext_lazy('Offered when choosing a location. '
                                    'Deactivating never changes existing user settings.'))

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'countries'

    @property
    def label(self):
        """Display name in the active language (the stored ``name`` is never changed)."""
        return gettext(self.name)

    def __str__(self):
        return self.label


class City(models.Model):
    """Cities a user can choose. Pharmacy search is limited to this city."""

    country = models.ForeignKey(Country, on_delete=models.CASCADE, related_name='cities')
    name = models.CharField(max_length=100)
    timezone = models.CharField(max_length=64, blank=True)

    is_active = models.BooleanField(default=True, help_text=gettext_lazy('Offered when choosing a location. '
                                    'Deactivating never changes existing user settings.'))

    class Meta:
        ordering = ['country__name', 'name']
        verbose_name_plural = 'cities'
        constraints = [
            models.UniqueConstraint(fields=['country', 'name'], name='unique_city_per_country'),
        ]

    @property
    def label(self):
        return gettext(self.name)

    def __str__(self):
        return f'{self.label}, {self.country.label}'


def avatar_upload_to(instance, filename):
    """Store avatars under a random name so URLs cannot be guessed."""
    ext = Path(filename).suffix.lower()
    return f'avatars/{uuid.uuid4().hex}{ext}'


class EmailUserManager(UserManager):
    """Users sign in with email. ``username`` is kept internally and
    generated automatically, so the existing table stays compatible."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError(gettext('An email address is required.'))
        email = self.normalize_email(email).lower()
        extra_fields.setdefault('username', uuid.uuid4().hex[:30])
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        if not extra_fields['is_staff'] or not extra_fields['is_superuser']:
            raise ValueError(gettext('Superuser must have is_staff=True and is_superuser=True.'))
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """MY HEALTH account. Signs in with email."""

    email = models.EmailField('email address', unique=True)
    birth_date = models.DateField(null=True, blank=True)
    country = models.ForeignKey(Country, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='users')
    city = models.ForeignKey(City, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='users')
    language = models.CharField(max_length=8, choices=LANGUAGE_CHOICES, default='en')
    timezone = models.CharField(max_length=64, default='UTC')  # validated in forms/serializers
    avatar = models.ImageField(upload_to=avatar_upload_to, null=True, blank=True)
    # Stage 9: an isolated medical profile of a family member (no password,
    # cannot sign in). It owns that person's records exactly like an account.
    is_family_profile = models.BooleanField(default=False, editable=False)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['first_name', 'last_name']

    objects = EmailUserManager()

    class Meta:
        verbose_name = 'user'
        verbose_name_plural = 'users'

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        if not self.username:
            self.username = uuid.uuid4().hex[:30]
        super().save(*args, **kwargs)

    @property
    def display_name(self):
        return self.get_full_name() or self.email

    @property
    def initials(self):
        parts = [self.first_name[:1], self.last_name[:1]]
        return (''.join(parts) or self.email[:1]).upper()

    PROFILE_FIELDS = ('first_name', 'last_name', 'birth_date', 'country', 'city',
                      'language', 'timezone', 'avatar')

    @property
    def profile_completion(self):
        """Percentage of profile fields the user has filled in."""
        filled = sum(1 for name in self.PROFILE_FIELDS if getattr(self, name))
        return round(filled * 100 / len(self.PROFILE_FIELDS))

    @property
    def missing_profile_fields(self):
        labels = {
            'first_name': gettext('First name'), 'last_name': gettext('Last name'),
            'birth_date': gettext('Date of birth'), 'country': gettext('Country'), 'city': gettext('City'),
            'language': gettext('Language'), 'timezone': gettext('Time zone'), 'avatar': gettext('Profile photo'),
        }
        return [labels[name] for name in self.PROFILE_FIELDS if not getattr(self, name)]


class MFADevice(models.Model):
    """Stage 16: one TOTP authenticator per account. The secret is stored ENCRYPTED with
    MFA_ENCRYPTION_KEY (Fernet), never in plain text; ``last_step`` blocks code replay."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='mfa_device')
    secret_encrypted = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_active(self):
        return self.confirmed_at is not None


class MFARecoveryCode(models.Model):
    """One-time recovery code, stored only as a SHA-256 hash (codes carry ~60 bits of randomness)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='mfa_recovery_codes')
    code_hash = models.CharField(max_length=64)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'code_hash'], name='unique_recovery_code_per_user')]
