from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class PlatformAdminConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.platform_admin'
    verbose_name = gettext_lazy('Platform administration')
