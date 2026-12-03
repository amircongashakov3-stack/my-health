"""Validation shared by web forms and the REST API."""

import datetime
from zoneinfo import available_timezones

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext

ALLOWED_AVATAR_FORMATS = {'JPEG', 'PNG', 'WEBP'}
ALLOWED_AVATAR_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp'}
MIN_BIRTH_DATE = datetime.date(1900, 1, 1)


def validate_birth_date(value):
    if value is None:
        return
    if value > timezone.localdate():
        raise ValidationError(gettext('Date of birth cannot be in the future.'))
    if value < MIN_BIRTH_DATE:
        raise ValidationError(gettext('Please enter a date after 1 January 1900.'))


def validate_timezone(value):
    if value not in available_timezones():
        raise ValidationError(gettext('Choose a valid time zone.'))


def validate_avatar(file):
    """Check size, extension and the real image format (not just the name)."""
    if not file:
        return
    max_bytes = settings.AVATAR_MAX_SIZE_MB * 1024 * 1024
    if file.size > max_bytes:
        raise ValidationError(gettext('The photo must be smaller than {AVATAR_MAX_SIZE_MB} MB.').format(AVATAR_MAX_SIZE_MB=settings.AVATAR_MAX_SIZE_MB))
    name = getattr(file, 'name', '') or ''
    ext = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
    if ext not in ALLOWED_AVATAR_EXTENSIONS:
        raise ValidationError(gettext('Upload a JPG, PNG or WebP image.'))
    # ImageField has already opened the file with Pillow; check the detected format.
    image = getattr(file, 'image', None)
    fmt = getattr(image, 'format', None)
    if fmt is not None and fmt not in ALLOWED_AVATAR_FORMATS:
        raise ValidationError(gettext('Upload a JPG, PNG or WebP image.'))


def validate_city_matches_country(country, city):
    if city is not None and country is None:
        raise ValidationError({'country': gettext('Choose a country before choosing a city.')})
    if city is not None and country is not None and city.country_id != country.pk:
        raise ValidationError({'city': gettext('This city does not belong to the selected country.')})


AVATAR_MAX_SIDE = 1024
AVATAR_MAX_PIXELS = 40_000_000


def sanitize_avatar(file):
    """Stage 16: re-encode a validated profile photo. Drops ALL metadata (EXIF, GPS location, camera
    data), applies the camera rotation, limits the size to 1024 px and refuses pixel bombs.
    Returns a new in-memory file with a neutral name (the storage path is random anyway)."""
    import io

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image, ImageOps, UnidentifiedImageError
    if not file:
        return file
    from apps.core import malware
    file.seek(0)
    malware.check(file.read())      # Stage 17: scanned before Pillow parses it
    try:
        file.seek(0)
        with Image.open(file) as original:
            if original.width * original.height > AVATAR_MAX_PIXELS:
                raise ValidationError(gettext('Upload a JPG, PNG or WebP image.'))
            fmt = original.format if original.format in ALLOWED_AVATAR_FORMATS else 'PNG'
            image = ImageOps.exif_transpose(original)
            image.thumbnail((AVATAR_MAX_SIDE, AVATAR_MAX_SIDE))
            if fmt == 'JPEG' and image.mode not in ('RGB', 'L'):
                image = image.convert('RGB')
            out = io.BytesIO()
            image.save(out, fmt, **({'quality': 88} if fmt in ('JPEG', 'WEBP') else {}))   # no exif= → metadata dropped
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValidationError(gettext('Upload a JPG, PNG or WebP image.')) from exc
    ext = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}[fmt]
    return SimpleUploadedFile(f'avatar.{ext}', out.getvalue(), content_type=f'image/{ext.replace("jpg", "jpeg")}')
