"""Django Admin MY HEALTH. Этот модуль загружается последним (backend_2 — последнее приложение).

/admin/ открыт только активным суперпользователям; повседневное управление — в /management/ (RBAC).
Модели с медицинскими и семейными данными (и данные сна) в админке не регистрируются.
"""

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext

from apps.ai_assistant.models import AIRequestMetadata
from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.doctors.models import Review

Polzovatel = get_user_model()


def tolko_superpolzovatel(zapros):
    polzovatel = zapros.user
    return bool(polzovatel.is_active and polzovatel.is_superuser and not getattr(polzovatel, 'is_family_profile', False))


admin.site.has_permission = tolko_superpolzovatel

for nazvanie_modeli in ('doctors.Appointment', 'family.FamilyMember', 'family.FamilyAccess', 'family.FamilyInvitation',
                        'notifications.Announcement'):
    model = apps.get_model(nazvanie_modeli)
    if admin.site.is_registered(model):
        admin.site.unregister(model)

if admin.site.is_registered(Polzovatel):
    admin.site.unregister(Polzovatel)


@admin.register(Polzovatel)
class AdminPolzovateley(admin.ModelAdmin):
    list_display = ('email', 'is_active', 'is_staff', 'is_superuser', 'date_joined', 'last_login')
    list_filter = ('is_active', 'is_staff', 'is_superuser', 'groups')
    search_fields = ('email', 'first_name', 'last_name')
    ordering = ('-date_joined',)
    fields = ('email', 'first_name', 'last_name', 'country', 'city', 'language', 'timezone', 'is_active', 'is_staff',
              'is_superuser', 'groups', 'date_joined', 'last_login')
    readonly_fields = ('email', 'date_joined', 'last_login', 'is_active', 'is_staff', 'is_superuser', 'groups')
    filter_horizontal = ('groups',)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_family_profile=False)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        bylo = Polzovatel.objects.get(pk=obj.pk)
        if bylo.is_superuser and bylo.is_active and not (obj.is_superuser and obj.is_active):
            drugie = Polzovatel.objects.filter(is_superuser=True, is_active=True, is_family_profile=False).exclude(pk=obj.pk)
            if not drugie.exists():
                raise PermissionDenied(gettext('The last active Super Admin cannot be suspended or demoted.'))
        if obj.pk == request.user.pk and (not obj.is_superuser or not obj.is_active):
            raise PermissionDenied(gettext('You cannot change your own account here.'))
        super().save_model(request, obj, form, change)
        if bylo.is_active != obj.is_active:
            log_action(AuditLog.Action.ACCOUNT_STATUS, request=request, user=request.user, target=obj.pk,
                       step='reactivate' if obj.is_active else 'suspend', reason='django-admin')
            if not obj.is_active:
                from apps.platform_admin.services import revoke_sessions
                revoke_sessions(obj)
        if (bylo.is_superuser, bylo.is_staff) != (obj.is_superuser, obj.is_staff):
            log_action(AuditLog.Action.ROLE_CHANGE, request=request, user=request.user, target=obj.pk,
                       reason='django-admin', fields=['is_superuser', 'is_staff'])

    def save_related(self, request, form, formsets, change):
        bylo = set(form.instance.groups.values_list('name', flat=True))
        super().save_related(request, form, formsets, change)
        stalo = set(form.instance.groups.values_list('name', flat=True))
        if bylo != stalo:
            log_action(AuditLog.Action.ROLE_CHANGE, request=request, user=request.user, target=form.instance.pk,
                       added=sorted(stalo - bylo), removed=sorted(bylo - stalo), reason='django-admin')


if admin.site.is_registered(Review):
    admin_otzyvov = admin.site._registry[Review]
    admin_otzyvov.readonly_fields = ('doctor', 'clinic', 'rating', 'comment', 'status', 'created_at')
    admin_otzyvov.exclude = ('patient', 'created_by', 'appointment')
    admin_otzyvov.inlines = []

if admin.site.is_registered(AIRequestMetadata):
    admin_ii = admin.site._registry[AIRequestMetadata]
    admin_ii.list_display = tuple(pole for pole in admin_ii.list_display if pole not in ('owner', 'message'))
    admin_ii.fields = tuple(pole for pole in (admin_ii.fields or ()) if pole not in ('owner', 'message'))
    admin_ii.readonly_fields = admin_ii.fields

admin.site.unregister(Group)


@admin.register(Group)
class AdminRoley(admin.ModelAdmin):
    """Роли создаются в коде (init_admin_roles) и здесь не меняются."""
    list_display = ('name',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
