# Google Gemini integration

## Setup

`AI_PROVIDER=gemini` and `AI_API_KEY` are read from `backend/.env`; a secret file works through
`AI_API_KEY_FILE`. The key:
- is passed only to the official SDK (`google-genai`, pinned `>=1.30,<2`; 1.75.0 is installed);
- is never logged, printed or rendered, and `repr(client)` hides it;
- is never visible to tests, because under `manage.py test` the settings force `AI_PROVIDER=''` and
  `AI_API_KEY=''`, so tests always run in mock mode.

Models (both configurable in `.env`):
- default `gemini-2.5-flash` (stable; images and PDF input, JSON-schema output);
- fallback `gemini-2.5-flash-lite`, used once when the main model is not found, overloaded or returns a
  server error.

Model availability depends on your Google account and region. It is confirmed only by the approved real
request.

## Design

All three AI features build their request once, in the existing provider-neutral form
(`claude_client.structured_request`). `apps/ai_assistant/services/gemini_client.py` translates that
request to `client.models.generate_content`:

| Request part | Gemini equivalent |
|---|---|
| system prompt | `system_instruction` |
| user/assistant history | `user`/`model` contents |
| photo/PDF | `inline_data` |
| JSON schema | `response_json_schema` with `application/json` |
| token limit | `max_output_tokens` plus a fixed thinking budget |

It then maps the answer back. Because of this, these stay unchanged for both providers:
- **Consent.** Nothing is sent without per-document or per-message consent.
- **Validation.**
  - Prescription and lab drafts must still be confirmed by the user.
  - Assistant answers are strictly validated.
  - Lab explanations use catalog IDs only.
- **Medical safety layer.** Urgent and self-harm guidance is deterministic and shown even when Gemini
  fails.
- **Privacy.**
  - Photos are re-encoded, which removes EXIF and GPS data.
  - PDFs are rebuilt without metadata.
  - Only status codes and error class names are logged.
- **Local OCR.** It is untouched; the "local" method never calls Gemini.

## Limits, timeouts and errors

| Item | Behaviour |
|---|---|
| Timeouts | Documents `AI_TIMEOUT_SECONDS` (120 s); assistant `AI_ASSISTANT_TIMEOUT_SECONDS` (60 s, 1 retry) |
| Retries | SDK retries for 408/5xx; 429 is not retried |
| Rate limits | Assistant: existing per-hour, per-day and per-minute limits. New: `AI_DOCUMENT_REQUESTS_PER_HOUR` (10) for scans and lab explanations, per medical profile, counted from consent events |
| Errors | 401/403 or an invalid key → "rejected the configured API key"; 429 → "busy"; 400 → "could not process"; 404/5xx → fallback model, then "unavailable"; timeout or network → "could not reach"; safety block → "declined"; MAX_TOKENS → "incomplete"; bad JSON → "could not be read" |

When the AI fails, the user can always enter the data manually.

## Tests

`apps/ai_assistant/tests_gemini.py` has 13 offline tests using a fake Gemini response. They cover:
- tests never loading the real key;
- request translation;
- the prescription and lab flows, with consent checked first;
- every error mapping, and the key never appearing in logs;
- the fallback model;
- the hourly limit;
- local OCR never calling Gemini;
- assistant timeout, token usage, consent, urgent guidance and strict validation.
