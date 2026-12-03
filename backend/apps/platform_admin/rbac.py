"""Administrative roles (Django groups) and capabilities (Django permissions).

Deny by default: a capability is granted only to an ACTIVE, non-family-profile account that is
a superuser or holds the permission through one of the role groups below. Permissions are read
from the database on every request (Django caches them per user object = per request), so a
revoked role takes effect on the next request.

No capability gives access to patients' medical records.
"""

from django.contrib.auth.models import Group, Permission
from django.utils.translation import gettext_lazy

APP = 'platform_admin'
ALL = ['view_dashboard', 'view_users', 'manage_users', 'manage_roles', 'manage_providers', 'moderate_content',
       'manage_directory', 'manage_catalog', 'manage_geography', 'handle_tickets', 'manage_announcements',
       'view_notifications_ops', 'retry_notifications', 'view_ai_ops', 'view_analytics', 'view_audit',
       'export_audit', 'view_config', 'manage_feature_flags', 'view_translations']

SUPER_ADMIN = 'super_admin'
# key -> (label, capabilities). "super_admin" is Django's is_superuser (all capabilities).
ROLES = {
    SUPER_ADMIN: (gettext_lazy('Super Admin'), ALL),
    'administrator': (gettext_lazy('Administrator'), ALL),
    'medical_moderator': (gettext_lazy('Medical Moderator'),
                          ['view_dashboard', 'manage_providers', 'moderate_content', 'manage_catalog',
                           'view_translations']),
    'support_manager': (gettext_lazy('Support Manager'), ['view_dashboard', 'view_users', 'handle_tickets']),
    'content_manager': (gettext_lazy('Content Manager'),
                        ['view_dashboard', 'manage_announcements', 'manage_directory', 'manage_geography',
                         'view_translations']),
    'analyst': (gettext_lazy('Analyst'),
                ['view_dashboard', 'view_analytics', 'view_notifications_ops', 'view_ai_ops']),
    'security_auditor': (gettext_lazy('Security Auditor'),
                         ['view_dashboard', 'view_users', 'view_audit', 'export_audit', 'view_config']),
}
GROUP_PREFIX = 'MY HEALTH · '
# Only a superuser may grant these (they include manage_roles / everything).
SUPERUSER_ONLY = {SUPER_ADMIN, 'administrator'}


def group_name(role):
    return GROUP_PREFIX + role


def role_of_group(name):
    return name[len(GROUP_PREFIX):] if name.startswith(GROUP_PREFIX) and name[len(GROUP_PREFIX):] in ROLES else None


def eligible(user):
    return bool(user and getattr(user, 'is_authenticated', False) and user.is_active
                and not getattr(user, 'is_family_profile', False))


def has_cap(user, cap):
    if cap not in ALL or not eligible(user):
        return False
    return user.is_superuser or user.has_perm(f'{APP}.{cap}')


def caps(user):
    return {c for c in ALL if has_cap(user, c)}


def is_admin(user):
    return has_cap(user, 'view_dashboard')


def roles_of(user):
    if user is None:
        return []
    out = [SUPER_ADMIN] if user.is_superuser else []
    out += [r for r in (role_of_group(g.name) for g in user.groups.all()) if r and r != SUPER_ADMIN]
    return out


def sync_groups():
    """Create/update the role groups and their permissions (idempotent). Never adds members."""
    perms = {p.codename: p for p in Permission.objects.filter(content_type__app_label=APP)}
    missing = [c for c in ALL if c not in perms]
    if missing:
        raise RuntimeError(f'Missing permissions {missing}: run migrate first.')
    result = {}
    for role, (_, capabilities) in ROLES.items():
        if role == SUPER_ADMIN:
            continue
        group, created = Group.objects.get_or_create(name=group_name(role))
        group.permissions.set([perms[c] for c in capabilities])
        result[role] = 'created' if created else 'updated'
    return result
