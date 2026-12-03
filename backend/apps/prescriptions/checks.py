from pathlib import Path

from django.conf import settings
from django.core.checks import Error, register
from django.utils.translation import gettext


@register()
def private_media_is_not_public(app_configs, **kwargs):
    """Prescription documents must never live inside a publicly served folder."""
    private = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    public = [Path(settings.MEDIA_ROOT)]
    if getattr(settings, 'STATIC_ROOT', None):
        public.append(Path(settings.STATIC_ROOT))
    public += [Path(p) for p in getattr(settings, 'STATICFILES_DIRS', [])]
    errors = []
    for folder in public:
        folder = folder.resolve()
        if private == folder or folder in private.parents or private in folder.parents:
            errors.append(Error(
                gettext('PRIVATE_MEDIA_ROOT ({private}) overlaps a public folder ({folder}).').format(private=private, folder=folder),
                hint=gettext('Store prescription documents outside MEDIA_ROOT and static folders.'),
                id='prescriptions.E001'))
    return errors
