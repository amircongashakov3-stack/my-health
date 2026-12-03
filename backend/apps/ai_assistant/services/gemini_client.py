"""Google Gemini backend (official ``google-genai`` SDK) behind the shared AI interface.

Every AI feature (assistant, prescription scanner, lab analyzer) builds its request once in the
provider-neutral shape used by ``claude_client.structured_request`` (system text, messages with
text / image / PDF blocks, a JSON schema, a token limit). This module translates that request to
``client.models.generate_content`` and maps the answer and errors back, so consent checks,
validation, the medical safety layer and logging rules stay exactly the same for both providers.

Privacy: the API key comes only from settings (``AI_API_KEY`` in .env) and is never logged or
shown. Only status codes and exception class names are logged — never prompts, documents,
answers or the key. Photos/PDFs are prepared by ``claude_client.prepare_document`` (EXIF/GPS and
PDF metadata removed) before they reach this module.
"""

import base64
import json
import logging

from django.conf import settings
from django.utils.translation import gettext

logger = logging.getLogger(__name__)

PROVIDER_LABEL = 'Google Gemini'
SDK_LOGGERS = ('google_genai', 'google.genai', 'google_genai.models', 'google.auth', 'urllib3', 'httpx', 'httpcore',
               'websockets')
THINKING_BUDGET = {'low': 512, 'medium': 2048, 'high': 4096}
REFUSAL_REASONS = {'SAFETY', 'PROHIBITED_CONTENT', 'BLOCKLIST', 'SPII', 'RECITATION', 'IMAGE_SAFETY',
                   'LANGUAGE', 'OTHER'}
FALLBACK_STATUSES = {404, 500, 502, 503, 504}


def sdk_available():
    try:
        import google.genai  # noqa: F401
    except ImportError:
        return False
    return True


def quiet_sdk_loggers():
    for name in SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


class GeminiClient:
    """Thin wrapper so callers can use ``with_options(timeout=…, max_retries=…)`` like the Anthropic SDK."""

    def __init__(self, timeout=None, max_retries=2):
        from google import genai
        from google.genai import types
        quiet_sdk_loggers()
        self.timeout = timeout or settings.AI_TIMEOUT_SECONDS
        self.max_retries = max_retries
        retry = types.HttpRetryOptions(attempts=max(1, max_retries + 1), initial_delay=1.0, max_delay=8.0,
                                       http_status_codes=[408, 500, 502, 503, 504])
        # HttpOptions.timeout is in milliseconds. 429 is NOT retried: the user gets "busy, try later".
        self._client = genai.Client(api_key=settings.AI_API_KEY,
                                    http_options=types.HttpOptions(timeout=int(self.timeout * 1000), retry_options=retry))

    def __repr__(self):                      # never include the key
        return f'<GeminiClient timeout={self.timeout}s retries={self.max_retries}>'

    def with_options(self, timeout=None, max_retries=None):
        return GeminiClient(timeout=timeout or self.timeout,
                            max_retries=self.max_retries if max_retries is None else max_retries)

    def generate(self, kwargs):
        model, contents, config = to_gemini(kwargs)
        return self._client.models.generate_content(model=model, contents=contents, config=config)


def make_client():
    return GeminiClient()


# ------------------------------------------------------------------ request translation

def _part(block):
    from google.genai import types
    kind = block.get('type')
    if kind == 'text':
        return types.Part.from_text(text=block['text'])
    if kind in ('image', 'document'):
        src = block['source']
        return types.Part.from_bytes(data=base64.standard_b64decode(src['data']), mime_type=src['media_type'])
    raise ValueError('unsupported content block')


def _contents(messages):
    from google.genai import types
    out = []
    for msg in messages:
        content = msg['content']
        blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else content
        out.append(types.Content(role='model' if msg['role'] == 'assistant' else 'user',
                                 parts=[_part(b) for b in blocks]))
    return out


def _schema(schema):
    """Gemini accepts JSON Schema via ``response_json_schema``; keep only the supported keywords."""
    if isinstance(schema, dict):
        return {k: _schema(v) for k, v in schema.items() if k not in ('$schema',)}
    if isinstance(schema, list):
        return [_schema(v) for v in schema]
    return schema


THINKING_LEVEL = {'low': 'LOW', 'medium': 'MEDIUM', 'high': 'HIGH'}
THINKING_HEADROOM = 4096            # output tokens reserved for thinking on level-based models


def is_legacy_model(model):
    """Gemini 1.x/2.x use thinking_budget and accept a low temperature. Gemini 3+ use thinking_level and
    must keep the default temperature (1.0): Google warns that lower values can cause looping."""
    name = (model or '').split('/')[-1]
    return name.startswith(('gemini-1', 'gemini-2'))


def to_gemini(kwargs):
    from google.genai import types
    effort = (kwargs.get('output_config') or {}).get('effort', 'medium')
    schema = ((kwargs.get('output_config') or {}).get('format') or {}).get('schema')
    if is_legacy_model(kwargs['model']):
        budget = THINKING_BUDGET.get(effort, 2048)
        thinking, temperature, headroom = types.ThinkingConfig(thinking_budget=budget), 0.2, budget
    else:
        # Gemini 3+: provider defaults for temperature and thinking (the configuration verified with the real
        # API on 2026-12-02); only the output limit leaves room for thinking tokens.
        thinking, temperature, headroom = None, None, THINKING_HEADROOM
    config = types.GenerateContentConfig(
        system_instruction=kwargs.get('system') or None,
        max_output_tokens=int(kwargs.get('max_tokens', 8000)) + headroom,   # thinking tokens count as output
        thinking_config=thinking,
        temperature=temperature,
        response_mime_type='application/json' if schema else None,
        response_json_schema=_schema(schema) if schema else None,
    )
    return kwargs['model'], _contents(kwargs['messages']), config


# ------------------------------------------------------------------ send + response mapping

def _status(exc):
    return getattr(exc, 'code', None) or getattr(exc, 'status_code', None)


def send_structured_with_usage(client, build, *, messages, models, errors_cls):
    """Same contract as ``claude_client.send_structured_with_usage``:
    returns ``(payload_dict, model_name, {'input_tokens', 'output_tokens'})``."""
    from google.genai import errors as genai_errors
    AIUnavailable, AIFailed = errors_cls
    quiet_sdk_loggers()
    response = used = None
    for attempt, model in enumerate(models):
        is_last = attempt == len(models) - 1
        try:
            response = client.generate(build(model))
            used = model
            break
        except genai_errors.APIError as exc:
            code = _status(exc)
            logger.warning('AI request to %s failed: HTTP %s (%s)', model, code or '?', type(exc).__name__)
            invalid_key = code == 400 and 'api key' in str(getattr(exc, 'message', '') or '').lower()
            if code in (401, 403) or invalid_key:
                raise AIUnavailable(gettext('The AI service rejected the configured API key.')) from None
            if code == 429:
                raise AIFailed(gettext('The AI service is busy. Please try again later.')) from None
            if code in FALLBACK_STATUSES and not is_last:
                continue                               # model not found / unavailable: try the fallback once
            if code == 400:
                raise AIFailed(messages['bad_request']) from None
            raise AIFailed(gettext('The AI service is unavailable. Please try again later.')) from None
        except Exception as exc:                       # timeouts, DNS, TLS, connection resets
            logger.warning('AI request to %s failed: connection error (%s)', model, type(exc).__name__)
            raise AIFailed(gettext('Could not reach the AI service.')) from None

    feedback = getattr(response, 'prompt_feedback', None)
    if feedback is not None and getattr(feedback, 'block_reason', None):
        raise AIFailed(messages['refusal'])
    candidates = getattr(response, 'candidates', None) or []
    if not candidates:
        raise AIFailed(gettext('The AI service returned no result.'))
    reason = str(getattr(candidates[0], 'finish_reason', '') or '').split('.')[-1].upper()
    if reason in REFUSAL_REASONS:
        raise AIFailed(messages['refusal'])
    if reason == 'MAX_TOKENS':
        raise AIFailed(messages['incomplete'])
    try:
        text = response.text
    except Exception:
        text = None
    if not text:
        raise AIFailed(gettext('The AI service returned no result.'))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        raise AIFailed(gettext('The AI result could not be read.')) from None
    if not isinstance(payload, dict):
        raise AIFailed(gettext('The AI result had an unexpected format.'))
    usage = getattr(response, 'usage_metadata', None)
    tokens = {'input_tokens': getattr(usage, 'prompt_token_count', None),
              'output_tokens': getattr(usage, 'candidates_token_count', None)}
    tokens = {k: v if isinstance(v, int) else None for k, v in tokens.items()}
    return payload, getattr(response, 'model_version', None) or used, tokens
