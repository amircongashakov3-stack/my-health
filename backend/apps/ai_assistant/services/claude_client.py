"""Shared AI client for every AI feature of MY HEALTH — Anthropic Claude or Google Gemini
(``AI_PROVIDER=anthropic|gemini``; Gemini is translated in ``gemini_client.py``).

What lives here (and is used by the prescription scanner and the lab analyzer):

* configuration check — AI is off unless ``AI_PROVIDER=anthropic`` and a key exist;
* client creation with timeouts/retries from settings;
* log protection — the SDK and its HTTP stack never log request bodies;
* image preparation — re-encode photos (drops EXIF such as GPS), size limits;
* one structured-output request with a single fallback to ``AI_FALLBACK_MODEL``
  when the main model is unavailable, and consistent error mapping.

Consent is NOT handled here: each feature checks its own explicit consent
before calling :func:`send_structured`.
"""

import base64
import json
import logging
import os
from dataclasses import dataclass, field

from django.conf import settings
from django.utils.translation import gettext, gettext_lazy

logger = logging.getLogger(__name__)

PROVIDER_LABEL = 'Anthropic Claude'

# The SDK's HTTP stack is httpx2/httpcore2 (older SDKs: httpx/httpcore).
SDK_LOGGERS = ('anthropic', 'httpx2', 'httpcore2', 'httpx', 'httpcore')

# Images are re-encoded before sending: this removes EXIF metadata (e.g. GPS
# location from phone cameras) and keeps the image within API size limits.
AI_IMAGE_MAX_SIDE = 2048
AI_IMAGE_MAX_BYTES = 4_500_000
# Main model unavailable: these statuses trigger one retry on AI_FALLBACK_MODEL
# (the SDK has already retried transient errors itself).
UNAVAILABLE_STATUSES = {404, 500, 502, 503, 504, 529}
SAFETY_FALLBACK_BETA = 'server-side-fallback-2026-07-01'


class AIUnavailable(Exception):
    pass


class AIConsentRequired(Exception):
    pass


class AIFailed(Exception):
    pass


@dataclass
class AIResult:
    provider: str
    model: str
    data: dict = field(default_factory=dict)


SUPPORTED_PROVIDERS = ('anthropic', 'gemini')


def provider_label():
    if settings.AI_PROVIDER == 'gemini':
        from .gemini_client import PROVIDER_LABEL as GEMINI
        return GEMINI
    return PROVIDER_LABEL


def is_configured():
    if settings.AI_PROVIDER == 'gemini':
        from . import gemini_client
        return bool(settings.AI_API_KEY) and gemini_client.sdk_available()
    if settings.AI_PROVIDER != 'anthropic':
        return False
    has_key = bool(settings.AI_API_KEY or os.environ.get('ANTHROPIC_API_KEY'))
    if not has_key:
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def quiet_sdk_loggers():
    """The SDK enables DEBUG logging (request bodies) when ANTHROPIC_LOG=debug
    is set; documents must never be logged, so pin these loggers."""
    for name in SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    from .gemini_client import SDK_LOGGERS as GEMINI_LOGGERS
    for name in GEMINI_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def check_rate_limit(user, now=None):
    """Per-account limit for document AI (prescription scan, lab scan, lab explanation): counted from
    the AI consent events of the last hour (the current one included). Raises AIFailed when exceeded."""
    import datetime

    from django.utils import timezone

    from apps.core.models import AuditLog
    now = now or timezone.now()
    used = AuditLog.objects.filter(user=user, action=AuditLog.Action.AI_CONSENT,
                                   created_at__gte=now - datetime.timedelta(hours=1)).count()
    if used > settings.AI_DOCUMENT_REQUESTS_PER_HOUR:
        raise AIFailed(gettext('AI limit reached ({n} requests per hour). Please try again later or enter the data '
                               'yourself.').format(n=settings.AI_DOCUMENT_REQUESTS_PER_HOUR))


def make_client():
    if settings.AI_PROVIDER == 'gemini':
        from . import gemini_client
        return gemini_client.make_client()
    import anthropic
    quiet_sdk_loggers()
    kwargs = {'timeout': settings.AI_TIMEOUT_SECONDS, 'max_retries': 2}
    if settings.AI_API_KEY:
        kwargs['api_key'] = settings.AI_API_KEY
    return anthropic.Anthropic(**kwargs)


def clean_pdf(content):
    """Copy only the pages into a new PDF: drops the document information
    (author, title, creator…), XMP metadata, attachments, forms' scripts and
    outlines. The visible pages and their text layer are kept."""
    import io

    import pypdfium2 as pdfium
    source = pdfium.PdfDocument(content)
    target = pdfium.PdfDocument.new()
    try:
        target.import_pages(source)
        buffer = io.BytesIO()
        target.save(buffer)
    finally:
        target.close()
        source.close()
    return buffer.getvalue()


def prepare_document(content, content_type):
    """Return (bytes, media_type) to send. Photos are re-encoded (no EXIF/GPS);
    PDFs are rebuilt from their pages only (no document metadata)."""
    if content_type == 'application/pdf':
        try:
            return clean_pdf(content), content_type
        except Exception as exc:
            raise AIFailed(gettext('The PDF could not be prepared for sending.')) from exc
    import io

    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(content)) as original:
        image = ImageOps.exif_transpose(original)
        image = image.convert('RGB')
    image.thumbnail((AI_IMAGE_MAX_SIDE, AI_IMAGE_MAX_SIDE))
    for quality in (90, 80, 70, 60):
        buffer = io.BytesIO()
        image.save(buffer, 'JPEG', quality=quality)  # no exif= → metadata dropped
        data = buffer.getvalue()
        if len(data) <= AI_IMAGE_MAX_BYTES:
            return data, 'image/jpeg'
    raise AIFailed(gettext('The photo is too large to send. Please upload a smaller photo.'))


def content_block(content, content_type):
    data = base64.standard_b64encode(content).decode('ascii')
    if content_type == 'application/pdf':
        return {'type': 'document',
                'source': {'type': 'base64', 'media_type': 'application/pdf', 'data': data}}
    return {'type': 'image',
            'source': {'type': 'base64', 'media_type': content_type, 'data': data}}


def structured_request(model, *, system, content, schema, max_tokens=16000, effort='medium'):
    """Keyword arguments for ``client.beta.messages.create`` with JSON-schema output."""
    return {
        'model': model,
        'max_tokens': max_tokens,
        'system': system,
        # Server-side fallback on a safety refusal (routes by refusal category).
        'betas': [SAFETY_FALLBACK_BETA],
        'fallbacks': 'default',
        'output_config': {
            'effort': effort,
            'format': {'type': 'json_schema', 'schema': schema},
        },
        'messages': [{'role': 'user', 'content': content}],
    }


def log_api_error(model, exc):
    # Status code and request id only: no message body, document or key.
    logger.warning('AI request to %s failed: HTTP %s (request id %s)', model,
                   getattr(exc, 'status_code', '?'), getattr(exc, 'request_id', None) or '-')


def model_chain():
    models = [settings.AI_MODEL]
    if settings.AI_FALLBACK_MODEL and settings.AI_FALLBACK_MODEL != settings.AI_MODEL:
        models.append(settings.AI_FALLBACK_MODEL)
    return models


DEFAULT_MESSAGES = {
    'bad_request': gettext_lazy('The AI service could not process this document.'),
    'refusal': gettext_lazy('The AI service declined to process this document.'),
    'incomplete': gettext_lazy('The AI response was incomplete.'),
}


def send_structured(client, build, *, messages=None):
    """Run one structured request (``build(model) -> kwargs``) with the model
    fallback chain and return ``(payload_dict, model_name)``.

    The caller must already have checked consent and :func:`is_configured`.
    """
    payload, model, _usage = send_structured_with_usage(client, build, messages=messages)
    return payload, model


def send_structured_with_usage(client, build, *, messages=None):
    """Same as :func:`send_structured`, plus ``usage`` = {'input_tokens',
    'output_tokens'} when the provider reports it (numbers only)."""
    msgs = {**DEFAULT_MESSAGES, **(messages or {})}
    if settings.AI_PROVIDER == 'gemini':
        from . import gemini_client
        return gemini_client.send_structured_with_usage(client, build, messages=msgs, models=model_chain(),
                                                        errors_cls=(AIUnavailable, AIFailed))
    import anthropic

    # Before any request, however the client was created: no request-body logging.
    quiet_sdk_loggers()
    models = model_chain()
    response = None
    for attempt, model in enumerate(models):
        is_last = attempt == len(models) - 1
        try:
            response = client.beta.messages.create(**build(model))
            break
        except anthropic.AuthenticationError as exc:
            log_api_error(model, exc)
            raise AIUnavailable(gettext('The AI service rejected the configured API key.')) from exc
        except anthropic.PermissionDeniedError as exc:
            log_api_error(model, exc)
            raise AIUnavailable(gettext('The configured API key cannot use this model.')) from exc
        except anthropic.RateLimitError as exc:
            log_api_error(model, exc)
            raise AIFailed(gettext('The AI service is busy. Please try again later.')) from exc
        except anthropic.BadRequestError as exc:
            log_api_error(model, exc)
            raise AIFailed(msgs['bad_request']) from exc
        except anthropic.APIStatusError as exc:
            log_api_error(model, exc)
            if exc.status_code in UNAVAILABLE_STATUSES and not is_last:
                continue  # main model unavailable: try the fallback model once
            raise AIFailed(gettext('The AI service is unavailable. Please try again later.')) from exc
        except anthropic.APIConnectionError as exc:
            logger.warning('AI request to %s failed: connection error (%s)', model,
                           type(exc).__name__)
            raise AIFailed(gettext('Could not reach the AI service.')) from exc

    if response.stop_reason == 'refusal':
        raise AIFailed(msgs['refusal'])
    if response.stop_reason == 'max_tokens':
        raise AIFailed(msgs['incomplete'])
    text = next((block.text for block in response.content if block.type == 'text'), None)
    if not text:
        raise AIFailed(gettext('The AI service returned no result.'))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIFailed(gettext('The AI result could not be read.')) from exc
    if not isinstance(payload, dict):
        raise AIFailed(gettext('The AI result had an unexpected format.'))
    usage = getattr(response, 'usage', None)
    tokens = {key: getattr(usage, key, None) if isinstance(getattr(usage, key, None), int) else None
              for key in ('input_tokens', 'output_tokens')}
    return payload, response.model, tokens
