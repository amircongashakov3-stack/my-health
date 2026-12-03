"""Stage 17: operational health report (admin page, `manage.py health_report`).

Statuses only — no secrets, host names, file paths, user data or medical values.
The public endpoints /healthz and /readyz return just "ok"/"unavailable".
"""

import datetime
import shutil
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone


def database_ok():
    try:
        with connection.cursor() as c:
            c.execute('SELECT 1')
            return c.fetchone()[0] == 1
    except Exception:
        return False


def scheduler():
    from apps.platform_admin.models import JobRun
    last = JobRun.objects.filter(name='run_notifications').first()
    if last is None:
        return {'status': 'never_run', 'last_run': None}
    age = (timezone.now() - (last.finished_at or last.started_at)).total_seconds() / 60
    status = 'ok' if last.ok and age <= settings.SCHEDULER_MAX_AGE_MINUTES else ('failed' if not last.ok and last.finished_at else 'stale')
    return {'status': status, 'last_run': last.started_at.isoformat(), 'minutes_ago': round(age, 1)}


def backups():
    from . import backup
    info = backup.last_status()
    if not info:
        return {'status': 'never_run'}
    finished = datetime.datetime.fromisoformat(info['finished_at'])
    hours = (timezone.now() - finished).total_seconds() / 3600
    status = 'failed' if not info.get('ok') else ('ok' if hours <= settings.BACKUP_MAX_AGE_HOURS else 'stale')
    return {'status': status, 'hours_ago': round(hours, 1), 'size': info.get('size')}


def storage():
    out = {}
    for key, path in (('media', settings.MEDIA_ROOT), ('private_media', settings.PRIVATE_MEDIA_ROOT)):
        p = Path(path)
        out[key] = 'ok' if p.exists() and p.is_dir() else 'missing'
    try:
        usage = shutil.disk_usage(settings.PRIVATE_MEDIA_ROOT if Path(settings.PRIVATE_MEDIA_ROOT).exists()
                                  else settings.BASE_DIR)
        out['disk_free_percent'] = round(usage.free * 100 / usage.total)
    except OSError:
        out['disk_free_percent'] = None
    return out


def notifications():
    from apps.notifications.models import NotificationDelivery as D
    since = timezone.now() - datetime.timedelta(hours=24)
    qs = D.objects.filter(scheduled_at__gte=since)
    return {str(s.value): qs.filter(status=s).count() for s in (D.Status.PENDING, D.Status.SENT, D.Status.FAILED)}


def report(include_requests=True):
    from apps.ai_assistant.services import assistant

    from backend_2.middleware import snimok_metrik

    from . import malware
    data = {
        'database': 'ok' if database_ok() else 'unavailable',
        'database_vendor': connection.vendor,
        'scheduler': scheduler(),
        'backups': backups(),
        'storage': storage(),
        'malware_scanner': malware.status(),
        'ai': 'connected' if assistant.status()['available'] else 'not_connected',
        'email': 'enabled' if settings.NOTIFICATIONS_EMAIL_ENABLED else 'mocked',
        'push': 'placeholder',
        'notifications_24h': notifications(),
    }
    if include_requests:
        data['requests'] = snimok_metrik()
    problems = []
    if data['database'] != 'ok':
        problems.append('database')
    if data['scheduler']['status'] != 'ok':
        problems.append('scheduler')
    if data['backups']['status'] != 'ok':
        problems.append('backups')
    if 'missing' in (data['storage']['media'], data['storage']['private_media']):
        problems.append('storage')
    if (data['storage']['disk_free_percent'] or 100) < 10:
        problems.append('disk_space')
    if not settings.DEBUG and data['malware_scanner'] != 'ok':
        problems.append('malware_scanner')
    data['problems'] = problems
    return data
