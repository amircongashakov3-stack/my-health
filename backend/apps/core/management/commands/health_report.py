"""Print the operational health report; exit code 1 if something needs attention.

    python manage.py health_report          # human-readable
    python manage.py health_report --json   # for monitoring / alerting scripts

Contains statuses and counts only — no secrets, paths or medical data.
"""

import json
import sys

from django.core.management.base import BaseCommand

from apps.core import health


class Command(BaseCommand):
    help = 'Report database, scheduler, backup, storage, scanner, AI and notification status.'

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--only', choices=['database', 'scheduler', 'backups'],
                            help='Check one component (container health checks).')

    def handle(self, *args, **options):
        if options['only']:
            status = {'database': lambda: 'ok' if health.database_ok() else 'unavailable',
                      'scheduler': lambda: health.scheduler()['status'],
                      'backups': lambda: health.backups()['status']}[options['only']]()
            self.stdout.write(f"{options['only']}: {status}")
            if status != 'ok':
                sys.exit(1)
            return
        data = health.report(include_requests=False)
        if options['json']:
            self.stdout.write(json.dumps(data, sort_keys=True))
        else:
            for key, value in data.items():
                self.stdout.write(f'{key}: {value}')
        if data['problems']:
            sys.exit(1)
