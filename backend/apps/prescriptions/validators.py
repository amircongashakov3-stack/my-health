"""Upload checks for prescription documents.

The file type is decided from the file's own bytes (magic numbers) and by
actually opening it — never from the file name or the browser's claim.
"""

import hashlib
import io
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError
from django.utils.translation import gettext

ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}
MAX_IMAGE_SIDE = 12000
MAX_IMAGE_PIXELS = 60_000_000


@dataclass
class CheckedUpload:
    content: bytes
    content_type: str
    pages: int
    sha256: str
    original_name: str


def _sniff(head):
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    if head.startswith(b'%PDF-'):
        return 'application/pdf'
    return None


def _check_image(content):
    try:
        with Image.open(io.BytesIO(content)) as img:
            width, height = img.size
            if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
                raise ValidationError(gettext('The image is too large. Please upload a smaller photo.'))
            if width < 200 or height < 200:
                raise ValidationError(gettext('The image is too small to read. Please upload a clearer photo.'))
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValidationError(gettext('This image file is damaged or not supported.')) from exc


def _check_pdf(content):
    import pypdfium2 as pdfium
    try:
        pdf = pdfium.PdfDocument(content)
    except pdfium.PdfiumError as exc:
        raise ValidationError(gettext('This PDF cannot be opened. It may be damaged or password-protected.')) from exc
    try:
        pages = len(pdf)
    finally:
        pdf.close()
    if pages == 0:
        raise ValidationError(gettext('This PDF has no pages.'))
    if pages > settings.PRESCRIPTION_MAX_PAGES:
        raise ValidationError(gettext('The PDF has {pages} pages. Upload at most {PRESCRIPTION_MAX_PAGES} pages.').format(pages=pages, PRESCRIPTION_MAX_PAGES=settings.PRESCRIPTION_MAX_PAGES))
    return pages


def check_upload(uploaded_file):
    """Validate an UploadedFile and return its checked bytes."""
    name = (uploaded_file.name or '').strip()
    ext = ('.' + name.rsplit('.', 1)[-1].lower()) if '.' in name else ''
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(gettext('Upload a photo (JPG, PNG, WebP) or a PDF.'))
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if uploaded_file.size > max_bytes:
        raise ValidationError(gettext('The file must be smaller than {MAX_UPLOAD_SIZE_MB} MB.').format(MAX_UPLOAD_SIZE_MB=settings.MAX_UPLOAD_SIZE_MB))
    if uploaded_file.size == 0:
        raise ValidationError(gettext('The file is empty.'))

    content = uploaded_file.read()
    from apps.core import malware
    malware.check(content)          # Stage 17: before any parsing, storage, OCR or AI
    content_type = _sniff(content[:16])
    if content_type is None:
        raise ValidationError(gettext('This file is not a supported image or PDF.'))
    is_pdf_name = ext == '.pdf'
    if is_pdf_name != (content_type == 'application/pdf'):
        raise ValidationError(gettext('The file content does not match its extension.'))

    pages = 1
    if content_type == 'application/pdf':
        pages = _check_pdf(content)
    else:
        _check_image(content)

    return CheckedUpload(
        content=content,
        content_type=content_type,
        pages=pages,
        sha256=hashlib.sha256(content).hexdigest(),
        original_name=name[-255:],
    )
