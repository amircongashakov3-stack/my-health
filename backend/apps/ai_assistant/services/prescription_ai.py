"""Optional AI recognition of prescriptions with Claude (Anthropic API).

Switched off unless ``AI_PROVIDER=anthropic`` and an API key are configured.
A document is sent only when the caller passes ``consent=True`` — the web
and API layers set that only after the user ticks the consent box for that
document. The model is told to copy what is written and to leave anything
unclear empty; its output is a *draft* the user must check and confirm.
"""

import logging

from django.conf import settings

logger = logging.getLogger(__name__)

PROVIDER_LABEL = 'Anthropic Claude'

SYSTEM_PROMPT = (
    'You transcribe medical prescriptions for the patient who owns them. '
    'Copy medicine names, strengths, dosage forms and instructions exactly as written. '
    'Never guess, complete, correct or normalise a medicine name or a dose. '
    'If any part is illegible, ambiguous or missing, return null for that field and '
    'describe the problem in "issues". Do not add advice, diagnoses or interpretations.'
)

USER_PROMPT = (
    'List every medicine on this prescription. For each one give: medicine_name, '
    'strength (e.g. "500 mg"), form (one of: tablet, capsule, syrup, suspension, '
    'solution, injection, drops, ointment, cream, gel, spray, inhaler, powder, '
    'suppository, patch, other — or null), instructions (as written), quantity, '
    'duration, source_text (the exact text you read for this medicine), '
    'legible (true only if every filled field is clearly readable) and issues. '
    'Also give doctor_name, clinic_name and issued_on (YYYY-MM-DD) if clearly written, else null.'
)

# anyOf is in the documented structured-output subset (type arrays are not listed).
_NULLABLE_STR = {'anyOf': [{'type': 'string'}, {'type': 'null'}]}
OUTPUT_SCHEMA = {
    'type': 'object',
    'properties': {
        'doctor_name': _NULLABLE_STR,
        'clinic_name': _NULLABLE_STR,
        'issued_on': _NULLABLE_STR,
        'items': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'medicine_name': _NULLABLE_STR,
                    'strength': _NULLABLE_STR,
                    'form': _NULLABLE_STR,
                    'instructions': _NULLABLE_STR,
                    'quantity': _NULLABLE_STR,
                    'duration': _NULLABLE_STR,
                    'source_text': _NULLABLE_STR,
                    'legible': {'type': 'boolean'},
                    'issues': {'type': 'array', 'items': {'type': 'string'}},
                },
                'required': ['medicine_name', 'strength', 'form', 'instructions', 'quantity',
                             'duration', 'source_text', 'legible', 'issues'],
                'additionalProperties': False,
            },
        },
    },
    'required': ['doctor_name', 'clinic_name', 'issued_on', 'items'],
    'additionalProperties': False,
}


# Shared infrastructure (kept importable from here for backward compatibility).
from .claude_client import (AI_IMAGE_MAX_BYTES, AI_IMAGE_MAX_SIDE, SDK_LOGGERS,  # noqa: E402,F401
                            UNAVAILABLE_STATUSES, AIConsentRequired, AIFailed, AIResult,
                            AIUnavailable, is_configured, log_api_error, prepare_document)
from . import claude_client  # noqa: E402
from django.utils.translation import gettext, gettext_lazy


def status():
    configured = is_configured()
    if configured:
        message = (gettext('Available. The document is sent to {PROVIDER_LABEL} only if you agree for that document.').format(PROVIDER_LABEL=claude_client.provider_label()))
    elif settings.AI_PROVIDER and settings.AI_PROVIDER not in claude_client.SUPPORTED_PROVIDERS:
        message = gettext('AI provider "{AI_PROVIDER}" is not supported.').format(AI_PROVIDER=settings.AI_PROVIDER)
    else:
        message = gettext('AI recognition is not connected on this server.')
    return {
        'available': configured,
        'provider': claude_client.provider_label() if configured else None,
        'model': settings.AI_MODEL if configured else None,
        'requires_consent': True,
        'message': message,
    }


def _quiet_sdk_loggers():
    claude_client.quiet_sdk_loggers()


def _client():
    # Module-level name kept so callers/tests can substitute the client here.
    return claude_client.make_client()


def _content_block(content, content_type):
    return claude_client.content_block(content, content_type)


def build_request(model, document_block):
    """The exact keyword arguments sent to ``client.beta.messages.create``."""
    return claude_client.structured_request(
        model, system=SYSTEM_PROMPT, schema=OUTPUT_SCHEMA,
        content=[document_block, {'type': 'text', 'text': USER_PROMPT}])


def _log_api_error(model, exc):
    log_api_error(model, exc)


def extract_prescription(content, content_type, *, consent):
    """Send the document to Claude and return the structured transcription."""
    if not consent:
        raise AIConsentRequired(gettext('The user has not agreed to send this document to an AI service.'))
    if not is_configured():
        raise AIUnavailable(gettext('AI recognition is not connected on this server.'))

    _quiet_sdk_loggers()
    data, media_type = prepare_document(content, content_type)
    block = _content_block(data, media_type)
    payload, model = claude_client.send_structured(
        _client(), lambda m: build_request(m, block),
        messages={'incomplete': gettext('The AI response was incomplete. Please enter the prescription manually.')})
    if not isinstance(payload.get('items', []), list):
        raise AIFailed(gettext('The AI result had an unexpected format.'))
    return AIResult(provider=settings.AI_PROVIDER or 'anthropic', model=model, data=payload)
