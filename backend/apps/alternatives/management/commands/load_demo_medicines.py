"""Load the fictional DEMO medicine catalogue (idempotent).

    python manage.py load_demo_medicines [--dry-run]

Run ``load_demo_pharmacies`` first if the DEMO pharmacy catalogue items should
be linked (links use stable ids; a later run links them)."""

from django.core.management.base import BaseCommand

from apps.alternatives.sources import demo


class Command(BaseCommand):
    help = 'Load fictional DEMO medicine products (never presented as real).'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Validate only; save nothing.')

    def handle(self, *args, **options):
        run = demo.load(dry_run=options['dry_run'])
        _report(self, run)


def _report(command, run):
    command.stdout.write(f'{run.get_result_display()}: {run.created} created, {run.updated} updated, '
                         f'{run.unchanged} unchanged, {run.skipped_older} older skipped, {run.rejected} rejected, '
                         f'{run.deactivated} deactivated')
    for error in run.errors[:50]:
        command.stdout.write(f'  {error["record"]}: {error["problem"]}')
