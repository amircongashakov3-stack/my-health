"""Staff: publish system announcements; see delivery diagnostics (channel,
status, attempts, error category). Notification texts are personal and are
not shown in the admin."""

from django.contrib import admin, messages

from . import producers
from .models import Announcement, NotificationDelivery


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ('title', 'created_at', 'published_at')
    readonly_fields = ('created_by', 'created_at', 'published_at')
    actions = ['publish']

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description='Publish to all active accounts (in-app)')
    def publish(self, request, queryset):
        total = sum(producers.announcement(item) for item in queryset)
        self.message_user(request, f'{total} notification(s) created.', messages.SUCCESS)


@admin.register(NotificationDelivery)
class NotificationDeliveryAdmin(admin.ModelAdmin):
    list_display = ('id', 'channel', 'status', 'attempts', 'scheduled_at', 'delivered_at', 'error_category')
    list_filter = ('channel', 'status', 'error_category')
    fields = ('channel', 'status', 'attempts', 'scheduled_at', 'locked_until', 'delivered_at', 'error_category')
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
