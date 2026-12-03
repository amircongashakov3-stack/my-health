"""Audit-log retention (Stage 16). Nothing is deleted unless you ask for it explicitly.

    python manage.py prune_audit_log                       # dry run with AUDIT_RETENTION_DAYS
    python manage.py prune_audit_log --days 730            # dry run: how many events are older than 730 days
    python manage.py prune_audit_log --days 730 --confirm  # delete them (records one 'audit_pruned' event)

Security events of the last 365 days are never removed (minimum enforced). Take a backup first.
"""

import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core.audit import log_action
from apps.core.models import AuditLog

MINIMUM_DAYS = 365


class Command(BaseCommand):
    help = 'Show (or with --confirm delete) audit events older than the retention period.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=None)
        parser.add_argument('--confirm', action='store_true')

    def handle(self, *args, **options):
        days = options['days'] or settings.AUDIT_RETENTION_DAYS
        if not days:
            raise CommandError('No retention period: set AUDIT_RETENTION_DAYS or pass --days.')
        if days < MINIMUM_DAYS:
            raise CommandError(f'Retention must be at least {MINIMUM_DAYS} days.')
        cutoff = timezone.now() - datetime.timedelta(days=days)
        old = AuditLog.objects.filter(created_at__lt=cutoff)
        count = old.count()
        if not options['confirm']:
            self.stdout.write(f'Dry run: {count} event(s) older than {days} days would be deleted. Add --confirm.')
            return
        deleted, _ = old.delete()
        log_action(AuditLog.Action.AUDIT_PRUNED, count=deleted, days=days)
        self.stdout.write(f'Deleted {deleted} event(s) older than {days} days.')
