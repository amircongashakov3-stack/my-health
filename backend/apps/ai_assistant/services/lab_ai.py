"""Optional AI features for lab reports (Claude, via the shared client).

1. ``extract_results`` — transcribe a lab report document. Sent only with the
   user's explicit consent for that document. Output is a DRAFT.
2. ``explain_results`` — match CONFIRMED results to the closed catalog of
   reviewed descriptions (``lab_catalog``). Sent only with explicit consent
   for that request, and only test names and units. The AI returns catalog
   ids only; no AI-written text is ever shown (see ``validate_explanation``).
"""

from django.conf import settings

from . import claude_client
from .claude_client import AIConsentRequired, AIFailed, AIResult, AIUnavailable, is_configured
from django.utils.translation import gettext, gettext_lazy

# ------------------------------------------------------------------ extraction

EXTRACT_SYSTEM = (
    'You transcribe laboratory test reports for the patient who owns them. Copy every test row '
    'exactly as printed: test name, result, unit and the laboratory\'s reference range. Never '
    'guess, correct, convert, translate or complete anything. Never add a reference range that is '
    'not printed on the report. If a part is illegible or missing, return null for it and describe '
    'the problem in "issues". Do not interpret results.'
)
EXTRACT_PROMPT = (
    'List every result row on this lab report. For each give: name, value (as printed, including '
    'any < or > sign), unit (as printed or null), reference_range (as printed on the same row or '
    'null), source_text (the exact text of the row), legible (true only if every filled field is '
    'clearly readable) and issues. Also give lab_name and collected_on (YYYY-MM-DD) if clearly printed.'
)
_S = {'anyOf': [{'type': 'string'}, {'type': 'null'}]}
EXTRACT_SCHEMA = {
    'type': 'object',
    'properties': {
        'lab_name': _S, 'collected_on': _S,
        'rows': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'name': _S, 'value': _S, 'unit': _S, 'reference_range': _S,
                           'source_text': _S, 'legible': {'type': 'boolean'},
                           'issues': {'type': 'array', 'items': {'type': 'string'}}},
            'required': ['name', 'value', 'unit', 'reference_range', 'source_text', 'legible', 'issues'],
            'additionalProperties': False}},
    },
    'required': ['lab_name', 'collected_on', 'rows'],
    'additionalProperties': False,
}


def status():
    configured = is_configured()
    return {
        'available': configured,
        'provider': claude_client.provider_label() if configured else None,
        'model': settings.AI_MODEL if configured else None,
        'requires_consent': True,
        'message': (gettext('Available. Sent to {PROVIDER_LABEL} only if you agree each time.').format(PROVIDER_LABEL=claude_client.provider_label())
                    if configured else gettext('AI is not connected on this server.')),
    }


def _client():
    return claude_client.make_client()


def extract_results(content, content_type, *, consent):
    if not consent:
        raise AIConsentRequired(gettext('The user has not agreed to send this document to an AI service.'))
    if not is_configured():
        raise AIUnavailable(gettext('AI recognition is not connected on this server.'))
    data, media_type = claude_client.prepare_document(content, content_type)
    block = claude_client.content_block(data, media_type)
    payload, model = claude_client.send_structured(
        _client(), lambda m: claude_client.structured_request(
            m, system=EXTRACT_SYSTEM, schema=EXTRACT_SCHEMA,
            content=[block, {'type': 'text', 'text': EXTRACT_PROMPT}]),
        messages={'incomplete': gettext('The AI response was incomplete. Please enter the results manually.')})
    if not isinstance(payload.get('rows', []), list):
        raise AIFailed(gettext('The AI result had an unexpected format.'))
    return AIResult(provider=settings.AI_PROVIDER or 'anthropic', model=model, data=payload)


# ------------------------------------------------------------------ explanation
#
# Design (no generated medical text is ever shown):
# * The AI receives only test names and units (no values, ranges, document,
#   names or dates) and may only pick an entry id from the closed catalog in
#   ``lab_catalog`` — or "none".
# * The server accepts a pick only if the result's unit is one of the entry's
#   units and the test name does not match a DIFFERENT catalog entry.
# * What the user sees is catalog text + fixed position templates driven by
#   the flag MY HEALTH computed from the laboratory's own range.

NONE_ID = 'none'
EXPLAIN_SYSTEM = (
    'You match laboratory test names to entries of a fixed catalog. For each result, return the id '
    'of the catalog entry that is clearly the same laboratory test, or "none" if the test is not in '
    'the catalog or the unit does not fit that test. Set certainty to "certain" only if the name '
    'unambiguously denotes that exact test; otherwise "uncertain". Do not explain, interpret or '
    'comment on anything.'
)
CERTAIN = 'certain'


def explain_schema():
    from . import lab_catalog
    return {
        'type': 'object',
        'properties': {
            'items': {'type': 'array', 'items': {
                'type': 'object',
                'properties': {
                    'result_id': {'type': 'integer'},
                    'catalog_id': {'type': 'string', 'enum': list(lab_catalog.IDS) + [NONE_ID]},
                    'certainty': {'type': 'string', 'enum': [CERTAIN, 'uncertain']},
                },
                'required': ['result_id', 'catalog_id', 'certainty'],
                'additionalProperties': False}},
        },
        'required': ['items'],
        'additionalProperties': False,
    }


def build_explain_payload(results):
    """What is sent: only an id, the test name and the unit of each result."""
    return [{'result_id': r.pk, 'test_name': r.name, 'unit': r.unit or None} for r in results]


def explain_results(results, *, consent):
    """Ask the AI to pick catalog ids. Returns AIResult whose data is the raw pick list."""
    if not consent:
        raise AIConsentRequired(gettext('The user has not agreed to send these results to an AI service.'))
    if not is_configured():
        raise AIUnavailable(gettext('AI explanations are not connected on this server.'))
    import json

    from . import lab_catalog
    prompt = ('Catalog:\n' + json.dumps(lab_catalog.prompt_listing(), ensure_ascii=False)
              + '\n\nResults:\n' + json.dumps(build_explain_payload(results), ensure_ascii=False))
    payload, model = claude_client.send_structured(
        _client(), lambda m: claude_client.structured_request(
            m, system=EXPLAIN_SYSTEM, schema=explain_schema(), max_tokens=4000, effort='low',
            content=[{'type': 'text', 'text': prompt}]),
        messages={'bad_request': gettext('The AI service could not process these results.'),
                  'refusal': gettext('The AI service declined to match these results.'),
                  'incomplete': gettext('The AI answer was incomplete.')})
    return AIResult(provider=settings.AI_PROVIDER or 'anthropic', model=model, data=payload)


def validate_explanation(payload, results, decisions=None):
    """Return (items, not_matched_count). Items are ids only:
    ``{'result_id', 'catalog_id', 'match'}`` with match:

    * ``name``       — the test name is a catalog name/alias and the unit fits
                       (decided by the server; shown);
    * ``user``       — the user earlier accepted this catalog entry for this
                       exact name and unit (shown);
    * ``ai_pending`` — an AI suggestion that passed every check; its
                       description is NOT shown until the user confirms it.

    An AI suggestion is dropped unless: the id is in the catalog, the unit
    fits that entry, the AI marked it "certain", the name does not match a
    different entry, and the user has not rejected it before. A unit match
    alone is never enough: the user must confirm.
    ``decisions``: {(name_key, unit_key, catalog_id): accepted} of this user.
    """
    from . import lab_catalog
    decisions = decisions or {}

    def keys(result):
        import re as _re
        return (_re.sub(r'\s+', ' ', (result.name or '').casefold()).strip()[:160],
                _re.sub(r'\s+', '', (result.unit or '').casefold()))

    by_id = {r.pk: r for r in results}
    picks, duplicates = {}, set()
    items = payload.get('items') if isinstance(payload, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get('result_id'), int):
            continue
        rid = item['result_id']
        if rid in picks:
            duplicates.add(rid)
        picks[rid] = item
    out = []
    for rid, result in by_id.items():
        nkey, ukey = keys(result)
        named = lab_catalog.match_by_name(result.name)
        if named is not None and lab_catalog.unit_fits(named, result.unit):
            out.append({'result_id': rid, 'catalog_id': named.id, 'match': 'name'})
            continue
        accepted_before = [cid for (n, u, cid), ok in decisions.items() if ok and (n, u) == (nkey, ukey)
                           and cid in lab_catalog.BY_ID and lab_catalog.unit_fits(lab_catalog.BY_ID[cid], result.unit)]
        if accepted_before and named is None:
            out.append({'result_id': rid, 'catalog_id': accepted_before[0], 'match': 'user'})
            continue
        pick = None if rid in duplicates else picks.get(rid)
        if not pick or pick.get('certainty') != CERTAIN:
            continue
        entry = lab_catalog.BY_ID.get(pick.get('catalog_id'))
        if entry is None or not lab_catalog.unit_fits(entry, result.unit):
            continue
        if named is not None and named.id != entry.id:
            continue   # the name says it is a different test
        if decisions.get((nkey, ukey, entry.id)) is False:
            continue   # the user said no before
        out.append({'result_id': rid, 'catalog_id': entry.id, 'match': 'ai_pending'})
    return out, len(by_id) - len(out)
