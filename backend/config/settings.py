"""
Django settings for MY HEALTH.

Secrets and environment-specific values are read from environment
variables (optionally loaded from ``backend/.env``). See ``.env.example``.
"""

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')

# Stage 17: secrets may come from files (Docker/systemd secrets), e.g. DB_PASSWORD_FILE=/run/secrets/db_password.
for _name in ('DJANGO_SECRET_KEY', 'MFA_ENCRYPTION_KEYS', 'DB_PASSWORD', 'BACKUP_ENCRYPTION_KEYS',
              'AI_API_KEY', 'EMAIL_HOST_PASSWORD'):
    _file = os.environ.get(_name + '_FILE')
    if _file and not os.environ.get(_name):
        with open(_file, encoding='utf-8') as _fh:
            os.environ[_name] = _fh.read().strip()


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def env_list(name, default=''):
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(',') if item.strip()]


# ---------------------------------------------------------------------------
# Core security
# ---------------------------------------------------------------------------

DEBUG = env_bool('DJANGO_DEBUG', default=False)

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    if DEBUG:
        # Development-only fallback. Never used when DEBUG is off.
        SECRET_KEY = 'dev-only-insecure-key-change-me'
    else:
        raise ImproperlyConfigured(
            'DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off.'
        )

ALLOWED_HOSTS = ['*'] if DEBUG else env_list('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1')
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')
# Stage 17: addresses of OUR reverse proxy (e.g. the Docker network). Only from these is X-Real-IP believed.
TRUSTED_PROXY_CIDRS = env_list('TRUSTED_PROXY_CIDRS')
if not DEBUG and env_bool('DJANGO_PRODUCTION', False):
    # Stage 17: a production deployment must name its hosts explicitly (no defaults, no wildcards).
    if not os.environ.get('DJANGO_ALLOWED_HOSTS') or '*' in ALLOWED_HOSTS:
        raise ImproperlyConfigured('DJANGO_ALLOWED_HOSTS must list the production host names.')
    if not CSRF_TRUSTED_ORIGINS or any(not o.startswith('https://') for o in CSRF_TRUSTED_ORIGINS):
        raise ImproperlyConfigured('DJANGO_CSRF_TRUSTED_ORIGINS must list the https:// origins.')
    if len(SECRET_KEY) < 50 or SECRET_KEY.startswith(('dev-', 'change-me', 'django-insecure')):
        raise ImproperlyConfigured('DJANGO_SECRET_KEY is too short or a placeholder.')


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_PARTY_APPS = [
    'rest_framework',
]

LOCAL_APPS = [
    'apps.core',
    'apps.accounts',
    'apps.health',
    'backend_2.son.apps.SonConfig',        # Сон и восстановление (app label 'sleep')
    'apps.prescriptions',
    'apps.medicines',
    'apps.pharmacies',
    'apps.reminders',
    'apps.family',
    'apps.reports',
    'apps.emergency',
    'apps.ai_assistant',
    'apps.alternatives',
    'apps.doctors',
    'apps.notifications',
    'apps.analytics',
    'apps.platform_admin',
    'backend_2.apps.Backend2Config',       # signals, admin, middleware, auth, forms, permissions
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'backend_2.middleware.ProverkaZdorovyaMiddleware',                       # Stage 17: /healthz, /readyz (status only)
    'backend_2.middleware.MetrikiZaprosovMiddleware',                     # Stage 17: counts + latency, no URLs/users
    'django.middleware.security.SecurityMiddleware',
    'apps.core.security.SecurityHeadersMiddleware',            # Stage 16: CSP, Permissions-Policy, private caching
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',              # cookie → Accept-Language → English
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.accounts.middleware.MFAMiddleware',                 # Stage 16: second factor on every route
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'apps.family.middleware.ProfileContextMiddleware',
    'backend_2.middleware.YazykPolzovatelyaMiddleware',            # signed-in account's saved language wins
    'backend_2.middleware.ChasovoyPoyasMiddleware',
    'apps.platform_admin.middleware.FeatureFlagMiddleware',   # Stage 15: optional modules only
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.template.context_processors.i18n',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.core.context_processors.site',
                'apps.family.context_processors.family',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# ---------------------------------------------------------------------------
# Database — single shared SQLite file for all modules
# ---------------------------------------------------------------------------

# Stage 16: environment-based configuration. SQLite stays the development default; PostgreSQL is
# prepared for Stage 17 (DB_ENGINE=postgresql + DB_NAME/DB_USER/DB_PASSWORD/DB_HOST/DB_PORT; needs psycopg).
DB_ENGINE = os.environ.get('DB_ENGINE', 'sqlite').strip().lower()
if DB_ENGINE in ('postgres', 'postgresql'):
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'myhealth'),
        'USER': os.environ.get('DB_USER', ''),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
        'CONN_MAX_AGE': int(os.environ.get('DB_CONN_MAX_AGE', '60')),
        'OPTIONS': {'sslmode': os.environ.get('DB_SSLMODE', 'prefer')},
        'ATOMIC_REQUESTS': False,
    }}
else:
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.environ.get('DB_NAME', str(BASE_DIR / 'db.sqlite3')),
        'OPTIONS': {'timeout': 20},          # wait for SQLite write locks instead of failing at once
    }}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = 'accounts.User'

LOGIN_URL = 'accounts:login'
LOGIN_REDIRECT_URL = 'core:dashboard'
LOGOUT_REDIRECT_URL = 'core:landing'

# Sessions: two weeks with "Remember me", otherwise until the browser closes.
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

# Password reset links are valid for 1 hour.
PASSWORD_RESET_TIMEOUT = 60 * 60

# Email: printed to the console in development; SMTP otherwise.
# Real email as soon as EMAIL_HOST and EMAIL_HOST_PASSWORD are set in .env; otherwise printed to the console.
EMAIL_BACKEND = os.environ.get(
    'DJANGO_EMAIL_BACKEND',
    'django.core.mail.backends.smtp.EmailBackend'
    if ((os.environ.get('EMAIL_HOST') and os.environ.get('EMAIL_HOST_PASSWORD')) or not DEBUG)
    else 'django.core.mail.backends.console.EmailBackend',
)
EMAIL_TIMEOUT = int(os.environ.get('EMAIL_TIMEOUT', '15'))
# python.org builds on macOS do not see the system root certificates: verify TLS (SMTP) against certifi's bundle.
try:
    import certifi
    os.environ.setdefault('SSL_CERT_FILE', certifi.where())
except ImportError:
    pass
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '').replace(' ', '')   # Google shows app passwords with spaces
EMAIL_USE_TLS = env_bool('EMAIL_USE_TLS', True)
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'MY HEALTH <no-reply@localhost>')

# Profile photos
AVATAR_MAX_SIZE_MB = 2

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
     'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# ---------------------------------------------------------------------------
# Internationalization
# ---------------------------------------------------------------------------

LANGUAGE_CODE = 'en'          # fallback language
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# Stage 14 — fully translated interface languages (native names). Only these
# are offered. See apps/core/i18n.py for planned languages and how to add one.
LANGUAGES = [
    ('en', 'English'),
    ('ru', 'Русский'),
    ('tg', 'Тоҷикӣ'),
]
LOCALE_PATHS = [BASE_DIR / 'locale']
LANGUAGE_COOKIE_NAME = 'myhealth_language'
LANGUAGE_COOKIE_AGE = 60 * 60 * 24 * 365
LANGUAGE_COOKIE_SAMESITE = 'Lax'
LANGUAGE_COOKIE_HTTPONLY = True
LANGUAGE_COOKIE_SECURE = not DEBUG


# ---------------------------------------------------------------------------
# Static and media files
# ---------------------------------------------------------------------------

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = Path(os.environ.get('STATIC_ROOT', BASE_DIR / 'staticfiles'))

MEDIA_URL = 'media/'
MEDIA_ROOT = Path(os.environ.get('MEDIA_ROOT', BASE_DIR / 'media'))

# Upload limits (medical documents: images / PDF). Validators per field
# are added in the modules that accept uploads.
MAX_UPLOAD_SIZE_MB = int(os.environ.get('MAX_UPLOAD_SIZE_MB', '10'))
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_SIZE_MB * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440  # larger files stream to temp disk
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o750     # Stage 17: no world access to stored uploads


# ---------------------------------------------------------------------------
# Django REST Framework — API for the web app and the future Flutter app
# ---------------------------------------------------------------------------

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 25,
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',
    ],
}


# ---------------------------------------------------------------------------
# Security hardening
# ---------------------------------------------------------------------------

SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False  # JS reads it to send X-CSRFToken on fetch()
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'

SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin'
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000        # Django default, stated explicitly (resource exhaustion)
DATA_UPLOAD_MAX_NUMBER_FILES = 10

# Production only (local HTTP development on port 8010 keeps working with DEBUG on).
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool('DJANGO_SECURE_SSL_REDIRECT', True)
    SECURE_HSTS_SECONDS = int(os.environ.get('DJANGO_HSTS_SECONDS', '31536000'))   # Stage 16: on by default
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('DJANGO_HSTS_INCLUDE_SUBDOMAINS', True)
    SECURE_HSTS_PRELOAD = env_bool('DJANGO_HSTS_PRELOAD', False)
    if env_bool('DJANGO_BEHIND_TLS_PROXY', False):          # only behind a trusted reverse proxy
        SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
        USE_X_FORWARDED_HOST = False      # Host comes from the proxy's own server_name, not the client
    # Stage 17: no CORS middleware is installed — the API is same-origin only (no cross-site browser access).

# Teaching-server demo over plain HTTP (no TLS certificate available). DEBUG stays off and every other
# protection stays on; only the flags that need HTTPS are relaxed, and a banner says "synthetic data only".
HTTP_DEMO = not DEBUG and env_bool('DJANGO_HTTP_DEMO', False)
if HTTP_DEMO:
    if env_bool('DJANGO_PRODUCTION', False):
        raise ImproperlyConfigured('DJANGO_HTTP_DEMO cannot be combined with DJANGO_PRODUCTION.')
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = LANGUAGE_COOKIE_SECURE = False
    SECURE_SSL_REDIRECT = False
    SECURE_HSTS_SECONDS = 0


# ---------------------------------------------------------------------------
# External integrations (optional). Empty = feature reports "not connected".
# ---------------------------------------------------------------------------

# Local OCR: 'auto' (first installed engine), 'macos_vision', 'tesseract', or 'none'.
OCR_PROVIDER = os.environ.get('OCR_PROVIDER', 'auto').strip().lower() or 'auto'

# External AI recognition is OFF unless AI_PROVIDER is set. Documents are
# sent only after the user gives explicit consent for that document.
AI_PROVIDER = os.environ.get('AI_PROVIDER', '').strip().lower()   # '' | 'anthropic' | 'gemini'
AI_API_KEY = os.environ.get('AI_API_KEY', '')
# Automated tests NEVER use the real provider or key from .env: mock mode only (tests enable a fake
# provider explicitly with override_settings). Real requests need the running server + user consent.
if len(sys.argv) > 1 and sys.argv[1] == 'test':
    AI_PROVIDER, AI_API_KEY = '', ''
_AI_DEFAULTS = {'gemini': ('gemini-2.5-flash', 'gemini-2.5-flash-lite')}.get(AI_PROVIDER,
                                                                         ('claude-opus-5-5', 'claude-opus-5'))
_TESTING = len(sys.argv) > 1 and sys.argv[1] == 'test'      # tests ignore every AI value from .env
AI_MODEL = _AI_DEFAULTS[0] if _TESTING else os.environ.get('AI_MODEL', _AI_DEFAULTS[0])
# Used once if the main model is unavailable (not found / overloaded / server error).
# Empty value disables this retry.
AI_FALLBACK_MODEL = _AI_DEFAULTS[1] if _TESTING else os.environ.get('AI_FALLBACK_MODEL', _AI_DEFAULTS[1])
AI_TIMEOUT_SECONDS = int(os.environ.get('AI_TIMEOUT_SECONDS', '120'))
# AI Health Assistant (Stage 11) — uses the same provider, key and models as above.
AI_ASSISTANT_TIMEOUT_SECONDS = int(os.environ.get('AI_ASSISTANT_TIMEOUT_SECONDS', '60'))
AI_DOCUMENT_REQUESTS_PER_HOUR = int(os.environ.get('AI_DOCUMENT_REQUESTS_PER_HOUR', '10'))   # scans + lab explanations
AI_ASSISTANT_REQUESTS_PER_HOUR = int(os.environ.get('AI_ASSISTANT_REQUESTS_PER_HOUR', '20'))
AI_ASSISTANT_REQUESTS_PER_DAY = int(os.environ.get('AI_ASSISTANT_REQUESTS_PER_DAY', '60'))
AI_ASSISTANT_MESSAGES_PER_MINUTE = int(os.environ.get('AI_ASSISTANT_MESSAGES_PER_MINUTE', '6'))
AI_ASSISTANT_MAX_CONTEXT_CHARS = int(os.environ.get('AI_ASSISTANT_MAX_CONTEXT_CHARS', '12000'))
AI_ASSISTANT_MAX_OUTPUT_TOKENS = int(os.environ.get('AI_ASSISTANT_MAX_OUTPUT_TOKENS', '4000'))

# Smart Notifications Center (Stage 12). E-mail delivery is OFF unless enabled
# here AND by the user per category; push is not implemented yet.
NOTIFICATIONS_EMAIL_ENABLED = env_bool('NOTIFICATIONS_EMAIL_ENABLED', False)
NOTIFICATIONS_SITE_URL = os.environ.get('NOTIFICATIONS_SITE_URL', '')
NOTIFICATIONS_MAX_PER_HOUR = int(os.environ.get('NOTIFICATIONS_MAX_PER_HOUR', '30'))
NOTIFICATIONS_RETENTION_DAYS = int(os.environ.get('NOTIFICATIONS_RETENTION_DAYS', '180'))

# Health Reports & Analytics (Stage 13). PDFs are generated locally with ReportLab.
ANALYTICS_EXPORTS_PER_HOUR = int(os.environ.get('ANALYTICS_EXPORTS_PER_HOUR', '20'))
REPORT_FONT_REGULAR = os.environ.get('REPORT_FONT_REGULAR', '')   # TTF with Cyrillic + Tajik letters
REPORT_FONT_BOLD = os.environ.get('REPORT_FONT_BOLD', '')

# Prescription documents are stored outside MEDIA_ROOT and are only served
# through an owner-checked view — never as public URLs.
# Pharmacy Finder: external services (see README → Pharmacy Finder for their rules)
EXTERNAL_USER_AGENT = os.environ.get('EXTERNAL_USER_AGENT', 'MY-HEALTH/0.1 (self-hosted health app)')
OVERPASS_ENDPOINT = os.environ.get('OVERPASS_ENDPOINT', 'https://overpass-api.de/api/interpreter')
MAP_TILE_URL = os.environ.get('MAP_TILE_URL', 'https://tile.openstreetmap.org/{z}/{x}/{y}.png')
MAP_ATTRIBUTION = os.environ.get(
    'MAP_ATTRIBUTION', '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors')

PRIVATE_MEDIA_ROOT = Path(os.environ.get('PRIVATE_MEDIA_ROOT', BASE_DIR / 'private_media'))
# Stage 17: local malware scanning (ClamAV clamd). Production default: on and fail-closed.
MALWARE_SCANNER = os.environ.get('MALWARE_SCANNER', 'off' if DEBUG else 'clamd').strip().lower()
MALWARE_SCANNER_HOST = os.environ.get('MALWARE_SCANNER_HOST', '127.0.0.1')
MALWARE_SCANNER_PORT = int(os.environ.get('MALWARE_SCANNER_PORT', '3310'))
MALWARE_SCANNER_SOCKET = os.environ.get('MALWARE_SCANNER_SOCKET', '')   # optional unix socket path
MALWARE_SCANNER_TIMEOUT = int(os.environ.get('MALWARE_SCANNER_TIMEOUT', '30'))
PRESCRIPTION_MAX_PAGES = int(os.environ.get('PRESCRIPTION_MAX_PAGES', '10'))


# ---------------------------------------------------------------------------
# Multi-factor authentication (Stage 16)
# ---------------------------------------------------------------------------

# Dedicated Fernet key(s) for MFA secrets, comma-separated; the FIRST encrypts, all decrypt (rotation).
# Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
MFA_ENCRYPTION_KEYS = env_list('MFA_ENCRYPTION_KEYS')
if not MFA_ENCRYPTION_KEYS:
    if not DEBUG:
        raise ImproperlyConfigured('MFA_ENCRYPTION_KEYS must be set when DJANGO_DEBUG is off.')
    import base64 as _b64
    import hashlib as _hl
    # Development only: a key derived from the (development) SECRET_KEY. Never used in production.
    MFA_ENCRYPTION_KEYS = [_b64.urlsafe_b64encode(_hl.sha256(('mfa-dev:' + SECRET_KEY).encode()).digest()).decode()]
MFA_ISSUER = os.environ.get('MFA_ISSUER', 'MY HEALTH')
MFA_REQUIRED_FOR_ADMINS = True            # privileged accounts must enrol before using admin routes
MFA_ADMIN_MAX_AGE_SECONDS = int(os.environ.get('MFA_ADMIN_MAX_AGE_SECONDS', str(8 * 3600)))
MFA_MAX_FAILURES = 5                      # per account per 15 minutes
LOGIN_MAX_FAILURES_PER_ACCOUNT = 5        # per 15 minutes
LOGIN_MAX_FAILURES_PER_IP = 20            # per 15 minutes
# Stage 17: encrypted backups. Separate key(s) — never reuse SECRET_KEY or MFA keys. First key encrypts.
BACKUP_ENCRYPTION_KEYS = env_list('BACKUP_ENCRYPTION_KEYS')
BACKUP_DIR = Path(os.environ.get('BACKUP_DIR', BASE_DIR.parent / 'backups' / 'encrypted'))
BACKUP_TEMP_DIR = os.environ.get('BACKUP_TEMP_DIR', '')          # plaintext staging (deleted after each run)
BACKUP_RETENTION_DAYS = int(os.environ.get('BACKUP_RETENTION_DAYS', '30'))   # used only by backup_prune --confirm
BACKUP_PG_DUMP = os.environ.get('BACKUP_PG_DUMP', 'pg_dump')
BACKUP_TIMEOUT = int(os.environ.get('BACKUP_TIMEOUT', '3600'))
BACKUP_MAX_AGE_HOURS = int(os.environ.get('BACKUP_MAX_AGE_HOURS', '26'))    # health: older = warning
SCHEDULER_MAX_AGE_MINUTES = int(os.environ.get('SCHEDULER_MAX_AGE_MINUTES', '5'))
# Large uploads are staged here during the request (Django deletes them afterwards); keep it private.
FILE_UPLOAD_TEMP_DIR = os.environ.get('FILE_UPLOAD_TEMP_DIR') or None
AUDIT_RETENTION_DAYS = int(os.environ.get('AUDIT_RETENTION_DAYS', '0')) or None   # None = keep everything


# ---------------------------------------------------------------------------
# Product
# ---------------------------------------------------------------------------

SITE_NAME = 'MY HEALTH'
SITE_TAGLINE = 'YOUR HEALTH. YOUR CONTROL.'
APP_VERSION = '0.1.0'


# ---------------------------------------------------------------------------
# Logging — medical content and secrets must never reach the logs.
# The Anthropic SDK and HTTP libraries log request bodies/headers at DEBUG
# (e.g. with ANTHROPIC_LOG=debug); they are pinned to WARNING here.
# ---------------------------------------------------------------------------

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'},
    },
    # stdout only; rotation is done by the container runtime (compose: json-file max-size/max-file).
    'formatters': {'plain': {'format': '%(asctime)s %(levelname)s %(name)s %(message)s'}},
    'root': {'handlers': ['console'], 'level': 'WARNING'},
    'loggers': {
        'django': {'handlers': ['console'], 'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
                   'propagate': False},
        # 'Not Found: /app/...' lines carry URLs only; request bodies are never logged.
        'gunicorn.error': {'level': 'INFO'},
        # SQL logging would print query parameters — i.e. medical values. Never below WARNING.
        'django.db.backends': {'level': 'WARNING'},
        'anthropic': {'level': 'WARNING'},
        'httpx': {'level': 'WARNING'},
        'httpcore': {'level': 'WARNING'},
        'httpx2': {'level': 'WARNING'},
        'httpcore2': {'level': 'WARNING'},
        'apps': {'level': 'INFO'},
    },
}
