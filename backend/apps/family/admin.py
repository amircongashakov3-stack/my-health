from django.contrib import admin

from .models import FamilyAccess, FamilyInvitation, FamilyMember


@admin.register(FamilyMember)
class FamilyMemberAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'relationship', 'kind', 'owner', 'archived_at')
    readonly_fields = ('profile_user', 'authority_confirmed_at')


@admin.register(FamilyAccess)
class FamilyAccessAdmin(admin.ModelAdmin):
    list_display = ('member', 'grantee', 'role', 'status', 'granted_at', 'revoked_at')


@admin.register(FamilyInvitation)
class FamilyInvitationAdmin(admin.ModelAdmin):
    list_display = ('inviter', 'kind', 'recipient_email', 'requested_role', 'status', 'expires_at')
    exclude = ('token_hash',)
