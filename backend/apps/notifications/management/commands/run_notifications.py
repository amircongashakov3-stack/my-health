"""Run the notification scheduler.

    python manage.py run_notifications            # one pass (for cron / launchd / systemd timers)
    python manage.py run_notifications --loop     # keep running, one pass every --interval seconds

Safe to run repeatedly and from more than one process (see apps/notifications/scheduler.py).
Stage 17: a pass is skipped while another pass holds the scheduler lock (no overlapping runs).
"""

import logging
import time

from django.core.management.base import BaseCommand

from apps.notifications import scheduler

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Create due notifications, cancel obsolete ones and deliver pending e-mail/push deliveries.'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true')
        parser.add_argument('--interval', type=int, default=60)

    def handle(self, *args, **options):
        from django.db import close_old_connections

        from apps.core.locks import single_instance

        while True:
            if options['loop']:
                close_old_connections()   # long-running loop: never reuse a dropped DB connection
            try:
                with single_instance('run_notifications') as got:
                    if got:
                        self._one_pass()
                    else:
                        self.stdout.write('skipped: another scheduler pass is running')
            except Exception as exc:
                if not options['loop']:
                    raise
                # Retry on the next interval; only the error type is logged (no medical content).
                logger.error('Scheduler pass failed: %s', type(exc).__name__)
            if not options['loop']:
                break
            time.sleep(max(10, options['interval']))

    def _one_pass(self):
        from django.utils import timezone

        from apps.platform_admin.models import JobRun
        run = JobRun.objects.create(name='run_notifications', started_at=timezone.now())
        try:
            stats = scheduler.run()
        except Exception:
            JobRun.objects.filter(pk=run.pk).update(finished_at=timezone.now(), ok=False)
            raise
        JobRun.objects.filter(pk=run.pk).update(finished_at=timezone.now(), ok=True, stats={
            'cancelled': stats['cancelled'], 'removed_old': stats['removed_old'],
            'announcements': stats.get('announcements', 0),
            'deliveries': stats['deliveries'] if isinstance(stats['deliveries'], dict) else {}})
        self.stdout.write(f'cancelled={stats["cancelled"]} deliveries={stats["deliveries"]} '
                          f'removed_old={stats["removed_old"]}')
