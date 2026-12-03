"""Interface languages (Stage 14).

Selection precedence (highest first)
1. The signed-in ACCOUNT's saved preference (``User.language``) — set in
   Settings/Profile or with the language selector. For a family profile the
   ACCOUNT's language is used, never the profile's.
2. The ``myhealth_language`` cookie — set when anyone (also an anonymous
   visitor) picks a language in the selector.
3. The browser's ``Accept-Language`` header (only supported languages).
4. English (``LANGUAGE_CODE``).

An explicit choice always updates both 1 (when signed in) and 2, so it always
wins over browser detection. The language is never inferred from country,
city, name or ethnicity, and changing it never changes country, city, time
zone or the open medical profile.

Adding a language (e.g. Uzbek ``uz``): add it to ``settings.LANGUAGES`` ONLY
when ``locale/uz/LC_MESSAGES/django.po`` and ``djangojs.po`` are complete
(``python manage.py i18n_build`` reports 100 % in docs/i18n-coverage.md), the medical glossary has
the language reviewed, PDF fonts cover its script, and — for Arabic or
Persian — RTL layouts are implemented and tested (``bidi`` languages are
refused until then).
"""

from django.conf import settings
from django.utils import translation

PLANNED = {  # not offered in the interface until complete (see module doc)
    'uz': "O'zbek", 'zh-hans': '中文', 'tr': 'Türkçe', 'ar': 'العربية', 'de': 'Deutsch',
    'fr': 'Français', 'es': 'Español', 'fa': 'فارسی',
}
RTL_NOT_READY = {'ar', 'fa'}


def supported_codes():
    return [code for code, _ in settings.LANGUAGES]


def normalize(code):
    """A supported language code, or None (never raises)."""
    if not isinstance(code, str):
        return None
    code = code.strip().lower().replace('_', '-')[:16]
    if code in supported_codes():
        return code
    base = code.split('-')[0]
    return base if base in supported_codes() else None


def current_language():
    """The active, supported language (for a new account: the visitor's explicit choice or browser language)."""
    return normalize(translation.get_language()) or settings.LANGUAGE_CODE


def account_language(account):
    if account is None or not getattr(account, 'is_authenticated', False):
        return None
    return normalize(getattr(account, 'language', ''))


def language_for(user):
    """The language to use when writing something FOR this account (notifications, PDFs)."""
    return account_language(user) or settings.LANGUAGE_CODE


def override_for(user):
    return translation.override(language_for(user))


def ldate(value, fmt='j M Y'):
    """Locale-aware date/time text in the ACTIVE language (Django format
    characters, e.g. 'D j M, H:i'). Month and weekday names follow the
    language; the value itself (and its time zone) is unchanged."""
    from django.utils.formats import date_format
    if value is None:
        return ''
    return date_format(value, fmt, use_l10n=True)
