"""Staff tools. Provider access and verification go ONLY through services:

* approving an application links an account to a doctor profile (provider
  access) — it does not verify anyone;
* "verified" is set only by adding a VerificationRecord (method + reference
  documented, the staff member recorded). DEMO entries are refused.
"""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from . import services
from .models import (Appointment, AppointmentEvent, Clinic, Doctor, ProviderApplication, Review, ReviewReport,
                     Specialty, VerificationRecord)
from django.utils.translation import gettext


@admin.register(Specialty)
class SpecialtyAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'is_active', 'sort_order')
    list_editable = ('is_active', 'sort_order')
    search_fields = ('name', 'code')


@admin.register(Clinic)
class ClinicAdmin(admin.ModelAdmin):
    list_display = ('name', 'kind', 'city', 'source', 'verification_status', 'is_active')
    list_filter = ('kind', 'source', 'verification_status', 'is_active')
    search_fields = ('name', 'address')
    readonly_fields = ('verification_status',)
    filter_horizontal = ('specialties',)


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'source', 'verification_status', 'user', 'accepts_appointments', 'is_active')
    list_filter = ('source', 'verification_status', 'is_active')
    search_fields = ('full_name',)
    readonly_fields = ('verification_status', 'user')
    filter_horizontal = ('specialties', 'clinics')


@admin.register(VerificationRecord)
class VerificationRecordAdmin(admin.ModelAdmin):
    list_display = ('target', 'method', 'reference', 'verified_by', 'verified_at', 'revoked_at')
    list_filter = ('method',)
    fields = ('doctor', 'clinic', 'method', 'reference', 'verified_by', 'verified_at', 'revoked_at')
    readonly_fields = ('verified_by', 'verified_at', 'revoked_at')
    actions = ['revoke']

    @admin.display(description=gettext('Doctor or clinic'))
    def target(self, obj):
        return obj.doctor or obj.clinic

    def has_change_permission(self, request, obj=None):
        return obj is None and super().has_change_permission(request, obj)    # records are append-only

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        try:
            record = services.verify(request.user, doctor=obj.doctor, clinic=obj.clinic, method=obj.method,
                                     reference=obj.reference, request=request)
        except (services.DoctorsError, ValidationError) as exc:
            raise PermissionDenied(str(exc))
        obj.pk = record.pk

    @admin.action(description=gettext('Revoke verification'))
    def revoke(self, request, queryset):
        for record in queryset.filter(revoked_at__isnull=True):
            services.revoke_verification(request.user, doctor=record.doctor, clinic=record.clinic, request=request)
        self.message_user(request, gettext('Revoked.'))


@admin.register(ProviderApplication)
class ProviderApplicationAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'user', 'specialty', 'licence_reference', 'status', 'created_at', 'reviewed_by')
    list_filter = ('status',)
    readonly_fields = [f.name for f in ProviderApplication._meta.fields]
    actions = ['approve', 'reject']

    def has_add_permission(self, request):
        return False

    @admin.action(description=gettext('Approve provider access (does not verify)'))
    def approve(self, request, queryset):
        for application in queryset:
            try:
                services.approve_application(request.user, application, request=request)
            except services.DoctorsError as exc:
                self.message_user(request, f'{application}: {exc}', messages.ERROR)
        self.message_user(request, gettext('Done. Verification is a separate step (Verification records).'))

    @admin.action(description=gettext('Reject'))
    def reject(self, request, queryset):
        for application in queryset:
            try:
                services.reject_application(request.user, application, request=request)
            except services.DoctorsError as exc:
                self.message_user(request, f'{application}: {exc}', messages.ERROR)


class EventInline(admin.TabularInline):
    model = AppointmentEvent
    extra = 0
    can_delete = False
    readonly_fields = ('from_status', 'to_status', 'actor', 'actor_role', 'note', 'created_at')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    """Read-only: status changes only through the provider/patient workflow."""
    list_display = ('doctor', 'starts_at', 'status', 'is_simulated')
    list_filter = ('status', 'is_simulated')
    readonly_fields = [f.name for f in Appointment._meta.fields]
    exclude = ('reason',)
    inlines = [EventInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ReportInline(admin.TabularInline):
    model = ReviewReport
    extra = 0
    can_delete = False
    readonly_fields = ('reporter', 'reason', 'created_at')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('doctor', 'rating', 'status', 'created_at')
    list_filter = ('status', 'rating')
    readonly_fields = ('appointment', 'doctor', 'clinic', 'rating', 'comment', 'status', 'created_at')
    exclude = ('patient', 'created_by')
    inlines = [ReportInline]
    actions = ['publish', 'remove']

    def has_add_permission(self, request):
        return False

    @admin.action(description=gettext('Publish (moderation passed)'))
    def publish(self, request, queryset):
        for review in queryset:
            services.moderate_review(request.user, review, True, request=request)

    @admin.action(description=gettext('Remove (moderation failed)'))
    def remove(self, request, queryset):
        for review in queryset:
            services.moderate_review(request.user, review, False, request=request)
