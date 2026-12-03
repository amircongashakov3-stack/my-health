"""Staff see request diagnostics only (status, model, tokens, duration, error
category). Conversations and messages are private to their author and are
deliberately NOT registered in the admin."""

from django.contrib import admin

from .models import AIRequestMetadata


@admin.register(AIRequestMetadata)
class AIRequestMetadataAdmin(admin.ModelAdmin):
    list_display = ('request_id', 'status', 'model', 'input_tokens', 'output_tokens', 'duration_ms', 'error_category',
                    'created_at')
    list_filter = ('status', 'error_category', 'model')
    fields = ('request_id', 'status', 'model', 'input_tokens', 'output_tokens', 'duration_ms', 'error_category',
              'created_at')
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
