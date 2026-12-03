"""Aggregated, privacy-preserving platform statistics.

Every number is a COUNT computed from the database at request time (nothing is invented or
estimated). No patient names, no medical values, no per-person health statistics. Groups
smaller than ``MIN_GROUP`` are shown as "<5" so that small groups cannot reveal individuals.
"""

import datetime
import os
import shutil
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import Avg, Count, Exists, OuterRef, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone
from django.utils.translation import gettext_lazy

User = get_user_model()
MIN_GROUP = 5
ACTIVE_DAYS = 30

# Definitions shown next to every metric (also in docs/administration.md).
DEFINITIONS = {
    'users_total': gettext_lazy('People with an account (family profiles are not counted).'),
    'users_active': gettext_lazy('Accounts that are not suspended and signed in during the last 30 days.'),
    'users_suspended': gettext_lazy('Accounts an administrator suspended (cannot sign in).'),
    'users_new': gettext_lazy('Accounts created during the last 30 days.'),
    'countries': gettext_lazy('Countries offered when choosing a location (active / all).'),
    'cities': gettext_lazy('Cities offered when choosing a location (active / all).'),
    'pharmacies': gettext_lazy('Visible pharmacy directory entries; DEMO entries counted separately.'),
    'doctors': gettext_lazy('Visible doctor entries. "Verified" counts only real (non-DEMO) entries with an active '
                            'verification record; DEMO entries are never verified.'),
    'clinics': gettext_lazy('Visible clinic entries; DEMO entries counted separately.'),
    'applications': gettext_lazy('Provider applications waiting for a decision (pending or under review).'),
    'tickets': gettext_lazy('Support tickets that are not resolved or closed.'),
    'deliveries': gettext_lazy('E-mail/push deliveries by status (in-app notifications need no delivery).'),
    'ai_requests': gettext_lazy('AI requests recorded during the last 30 days (metadata only).'),
}


def suppress(n):
    """Small groups are not shown exactly."""
    return n if n >= MIN_GROUP or n == 0 else f'<{MIN_GROUP}'


def people():
    return User.objects.filter(is_family_profile=False)


def overview(now=None):
    from apps.accounts.models import City, Country
    from apps.doctors.models import Clinic, Doctor, ProviderApplication, VerificationRecord
    from apps.notifications.models import NotificationDelivery
    from apps.pharmacies.models import Pharmacy

    from .models import SupportTicket
    now = now or timezone.now()
    since = now - datetime.timedelta(days=ACTIVE_DAYS)
    users = people()
    real_verified = Doctor.objects.filter(is_active=True, verification_status='verified').exclude(
        source__kind='demo').filter(Exists(VerificationRecord.objects.filter(doctor=OuterRef('pk'),
                                                                             revoked_at__isnull=True)))
    return {
        'users_total': users.count(),
        'users_active': users.filter(is_active=True, last_login__gte=since).count(),
        'users_suspended': users.filter(is_active=False).count(),
        'users_new': users.filter(date_joined__gte=since).count(),
        'countries': (Country.objects.filter(is_active=True).count(), Country.objects.count()),
        'cities': (City.objects.filter(is_active=True).count(), City.objects.count()),
        'pharmacies': (Pharmacy.objects.filter(is_active=True).exclude(source__kind='demo').count(),
                       Pharmacy.objects.filter(is_active=True, source__kind='demo').count()),
        'doctors': (Doctor.objects.filter(is_active=True).exclude(source__kind='demo').count(),
                    Doctor.objects.filter(is_active=True, source__kind='demo').count(), real_verified.count()),
        'clinics': (Clinic.objects.filter(is_active=True).exclude(source__kind='demo').count(),
                    Clinic.objects.filter(is_active=True, source__kind='demo').count()),
        'applications': ProviderApplication.objects.filter(status__in=['pending', 'under_review']).count(),
        'tickets': SupportTicket.objects.exclude(status__in=['resolved', 'closed']).count(),
        'deliveries': dict(NotificationDelivery.objects.values_list('status').annotate(n=Count('id'))),
        'ai_requests': ai_ops(now)['total'],
        'health': health(),
    }


def registrations_by_month(months=12, now=None):
    now = now or timezone.now()
    start = (now - datetime.timedelta(days=31 * (months - 1))).replace(day=1, hour=0, minute=0, second=0,
                                                                       microsecond=0)
    rows = dict(people().filter(date_joined__gte=start).annotate(m=TruncMonth('date_joined'))
                .values_list('m').annotate(n=Count('id')))
    out, cursor = [], start
    for _ in range(months):
        key = next((k for k in rows if k.year == cursor.year and k.month == cursor.month), None)
        out.append((cursor.strftime('%Y-%m'), rows.get(key, 0) if key else 0))
        cursor = (cursor + datetime.timedelta(days=32)).replace(day=1)
    return out


def active_by_month(months=6, now=None):
    """Accounts whose LAST sign-in falls in each month (a lower bound: earlier activity of the
    same account is not stored, so this is not a full monthly-active count)."""
    now = now or timezone.now()
    start = (now - datetime.timedelta(days=31 * (months - 1))).replace(day=1, hour=0, minute=0, second=0,
                                                                       microsecond=0)
    rows = dict(people().filter(last_login__gte=start).annotate(m=TruncMonth('last_login'))
                .values_list('m').annotate(n=Count('id')))
    return [(k.strftime('%Y-%m'), suppress(v)) for k, v in sorted(rows.items())]


def distribution(field, label_attr=None):
    rows = people().values_list(field).annotate(n=Count('id')).order_by('-n')
    return [(name if name not in (None, '') else '—', suppress(n)) for name, n in rows]


def module_usage():
    """Number of ACCOUNTS that used each module at least once (no per-person data)."""
    from apps.ai_assistant.models import AIConversation
    from apps.doctors.models import Appointment
    from apps.health.models import Measurement
    from apps.medicines.models import Medication
    from apps.prescriptions.models import Prescription
    from apps.reports.models import LabReport

    def owners(model, field='user'):
        return suppress(model.objects.values(field).distinct().count())
    return [
        (gettext_lazy('Personal Health'), owners(Measurement)),
        (gettext_lazy('Prescriptions'), owners(Prescription)),
        (gettext_lazy('Medicines'), owners(Medication)),
        (gettext_lazy('Lab Reports'), owners(LabReport)),
        (gettext_lazy('Appointments'), owners(Appointment, 'patient')),
        (gettext_lazy('AI Assistant'), owners(AIConversation, 'owner')),
    ]


def provider_stats():
    from apps.doctors.models import Clinic, Doctor, ProviderApplication, Review
    return {
        'applications': dict(ProviderApplication.objects.values_list('status').annotate(n=Count('id'))),
        'doctors_by_source': list(Doctor.objects.values_list('source__kind').annotate(n=Count('id'))),
        'clinics_by_source': list(Clinic.objects.values_list('source__kind').annotate(n=Count('id'))),
        'reviews': dict(Review.objects.values_list('status').annotate(n=Count('id'))),
    }


def ticket_stats():
    from .models import SupportTicket
    return {'by_status': dict(SupportTicket.objects.values_list('status').annotate(n=Count('id'))),
            'by_category': dict(SupportTicket.objects.values_list('category').annotate(n=Count('id')))}


def notification_ops():
    from apps.notifications.models import Notification, NotificationDelivery

    from .models import JobRun
    deliveries = NotificationDelivery.objects
    last = JobRun.objects.filter(name='run_notifications').first()
    return {
        'by_status': dict(deliveries.values_list('status').annotate(n=Count('id'))),
        'by_channel': list(deliveries.values_list('channel', 'status').annotate(n=Count('id')).order_by('channel')),
        'errors': dict(deliveries.exclude(error_category='').values_list('error_category').annotate(n=Count('id'))),
        'retries': deliveries.filter(attempts__gt=1).count(),
        'retryable': deliveries.filter(status='failed', error_category='transport').count(),
        'by_category': dict(Notification.objects.values_list('category').annotate(n=Count('id'))),
        'pending': deliveries.filter(status='pending').count(),
        'last_run': last,
        'email_enabled': settings.NOTIFICATIONS_EMAIL_ENABLED,
    }


def ai_ops(now=None):
    from apps.ai_assistant.models import AIRequestMetadata as M
    now = now or timezone.now()
    qs = M.objects.filter(created_at__gte=now - datetime.timedelta(days=ACTIVE_DAYS))
    agg = qs.aggregate(avg=Avg('duration_ms'), tin=Sum('input_tokens'), tout=Sum('output_tokens'))
    by_status = dict(qs.values_list('status').annotate(n=Count('id')))
    return {
        'total': qs.count(),
        'by_status': by_status,
        'ok': by_status.get('ok', 0),
        'failed': by_status.get('failed', 0),
        'errors': dict(qs.exclude(error_category='').values_list('error_category').annotate(n=Count('id'))),
        'rate_limited': qs.filter(error_category='rate_limited').count(),
        'avg_ms': round(agg['avg']) if agg['avg'] is not None else None,
        'input_tokens': agg['tin'], 'output_tokens': agg['tout'],
        'models': list(qs.exclude(model='').values_list('model').annotate(n=Count('id'))),
        'provider': settings.AI_PROVIDER or '',
        'model': settings.AI_MODEL,
        'configured': bool(settings.AI_PROVIDER and settings.AI_API_KEY),
        'limits': {'per_hour': settings.AI_ASSISTANT_REQUESTS_PER_HOUR, 'per_day': settings.AI_ASSISTANT_REQUESTS_PER_DAY,
                   'per_minute': settings.AI_ASSISTANT_MESSAGES_PER_MINUTE},
    }


def health():
    """Database and storage checks (no paths or secrets are returned)."""
    out = {}
    try:
        with connection.cursor() as c:
            c.execute('PRAGMA quick_check' if connection.vendor == 'sqlite' else 'SELECT 1')
            out['database'] = (c.fetchone() or [''])[0] in ('ok', 1)
    except Exception:
        out['database'] = False
    for key, path in (('media', settings.MEDIA_ROOT), ('private_media', settings.PRIVATE_MEDIA_ROOT)):
        p = Path(path)
        out[key] = p.exists() and os.access(p, os.W_OK)
    try:
        usage = shutil.disk_usage(settings.BASE_DIR)
        out['disk_free_percent'] = round(usage.free * 100 / usage.total)
    except OSError:
        out['disk_free_percent'] = None
    return out


def configuration():
    """Safe configuration summary. Secrets are reported only as "set"/"not set"."""
    from . import services
    return {
        'version': getattr(settings, 'APP_VERSION', ''),
        'environment': 'development' if settings.DEBUG else 'production',
        'debug': settings.DEBUG,
        'languages': [code for code, _ in settings.LANGUAGES],
        'ai': {'provider': settings.AI_PROVIDER or None, 'model': settings.AI_MODEL,
               'key_set': bool(settings.AI_API_KEY)},
        'ocr_provider': settings.OCR_PROVIDER,
        'email_enabled': settings.NOTIFICATIONS_EMAIL_ENABLED,
        'push': 'placeholder',
        'scheduler': 'run_notifications --loop (container "scheduler" / systemd unit)',
        'flags': {k: services.flag_enabled(k) for k in services.FLAGS},
        'limits': {
            'notifications_per_hour': settings.NOTIFICATIONS_MAX_PER_HOUR,
            'notification_retention_days': settings.NOTIFICATIONS_RETENTION_DAYS,
            'analytics_exports_per_hour': settings.ANALYTICS_EXPORTS_PER_HOUR,
            'ai_requests_per_hour': settings.AI_ASSISTANT_REQUESTS_PER_HOUR,
            'ai_requests_per_day': settings.AI_ASSISTANT_REQUESTS_PER_DAY,
            'admin_actions_per_minute': services.ADMIN_ACTIONS_PER_MINUTE,
        },
        'health': health(),
        'ops': _ops(),
    }


def _ops():
    from apps.core import health as core_health
    return core_health.report()


def translations():
    """Catalog status per language, read from the compiled .po files (read-only)."""
    import polib
    out = []
    base = Path(settings.BASE_DIR) / 'locale'
    for code, name in settings.LANGUAGES:
        if code == 'en':
            out.append({'code': code, 'name': name, 'total': None, 'translated': None, 'missing': 0, 'fuzzy': 0,
                        'percent': 100})
            continue
        total = translated = fuzzy = 0
        for domain in ('django', 'djangojs'):
            path = base / code / 'LC_MESSAGES' / f'{domain}.po'
            if not path.exists():
                continue
            po = polib.pofile(str(path))
            total += len([e for e in po if not e.obsolete])
            translated += len(po.translated_entries())
            fuzzy += len(po.fuzzy_entries())
        out.append({'code': code, 'name': name, 'total': total, 'translated': translated,
                    'missing': total - translated, 'fuzzy': fuzzy,
                    'percent': round(translated * 100 / total, 1) if total else 0})
    return out


def missing_entries(code, limit=200):
    import polib
    if code not in [c for c, _ in settings.LANGUAGES] or code == 'en':
        return []
    path = Path(settings.BASE_DIR) / 'locale' / code / 'LC_MESSAGES' / 'django.po'
    if not path.exists():
        return []
    po = polib.pofile(str(path))
    return [e.msgid for e in po.untranslated_entries()][:limit]


def glossary_text():
    path = Path(settings.BASE_DIR).parent / 'docs' / 'medical-glossary.md'
    return path.read_text(encoding='utf-8') if path.exists() else ''


def coverage_by_city():
    """Per city: accounts (small groups suppressed in the template), visible pharmacies and clinics."""
    from apps.accounts.models import City
    return City.objects.select_related('country').annotate(
        users_n=Count('users', filter=Q(users__is_family_profile=False), distinct=True),
        pharmacies_n=Count('pharmacies', filter=Q(pharmacies__is_active=True), distinct=True),
        clinics_n=Count('clinics', filter=Q(clinics__is_active=True), distinct=True),
    ).order_by('country__name', 'name')
