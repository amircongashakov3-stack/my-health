from django.apps import AppConfig


class Backend2Config(AppConfig):
    name = 'backend_2'
    verbose_name = 'MY HEALTH backend_2'

    def ready(self):
        from . import signals  # noqa: F401
