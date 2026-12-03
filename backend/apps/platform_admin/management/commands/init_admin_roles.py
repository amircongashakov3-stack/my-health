"""Create or update the administrative role groups and their permissions.

    python manage.py init_admin_roles

Idempotent. It never creates accounts, never sets passwords and never adds anyone to a role.
Create the first Super Admin with Django's own command (you choose the password):

    python manage.py createsuperuser
"""

from django.core.management.base import BaseCommand

from apps.platform_admin import rbac


class Command(BaseCommand):
    help = 'Create/update administrative role groups (no users, no passwords).'

    def handle(self, *args, **options):
        for role, state in rbac.sync_groups().items():
            self.stdout.write(f'{rbac.group_name(role)}: {state}')
        self.stdout.write('Super Admin = Django superuser (python manage.py createsuperuser). No members were added.')
