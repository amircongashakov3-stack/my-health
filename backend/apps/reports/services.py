"""Lab report workflows shared by web views and the REST API."""

import datetime
import hashlib
import json
import logging
import re
from decimal import Decimal

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.ai_assistant.services import claude_client, lab_ai, lab_catalog, ocr
from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.prescriptions.services import METHOD_AI, METHOD_LOCAL, METHOD_NONE, METHODS  # shared choices

from .models import (LabAnalyte, LabAnalyteMerge, LabCatalogMatch, LabDocument, LabExplanation, LabReport, LabReportVersion,
                     LabResult, name_key, unit_key)
from .parser import parse_lines, parse_range, parse_value
from django.utils.translation import gettext, gettext_lazy

logger = logging.getLogger(__name__)
Recognition = LabReport.Recognition
EXPLANATION_NOTE = (gettext_lazy('These are general, reviewed descriptions of what each test measures — not a '
                    'diagnosis and not advice. Only your doctor can interpret results together with '
                    "your health history. A value outside the laboratory's range is not by itself a "
                    'diagnosis.'))


def scanner_status():
    return {'local_ocr': ocr.status(), 'ai': lab_ai.status()}


def local_method_problem(checked, status=None):
    """Why local recognition cannot read this upload here, or None (PDFs always accepted)."""
    status = status or scanner_status()
    if checked.content_type != 'application/pdf' and not status['local_ocr']['images']:
        return (gettext('Photos cannot be read on this server: no text recognition engine is installed. '
                'Upload a PDF that contains text, or choose “Just save the document” and type '
                'the results yourself.'))
    return None


def _clean(value, limit):
    return (value or '').strip()[:limit]


def _parse_date(value):
    try:
        day = datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None
    return day if day and day <= timezone.localdate() else None


# ------------------------------------------------------------------ create

MAX_RECOGNISED_TEXT = 200_000
TEXT_CUT_NOTE = gettext_lazy('The document has more text than can be kept; only the beginning was stored. ')


def _keep_text(text):
    """(text to store, was_cut) — the cut is never silent."""
    return text[:MAX_RECOGNISED_TEXT], len(text) > MAX_RECOGNISED_TEXT


def _unread_note(report):
    if not report.unread_pages:
        return ''
    pages = ', '.join(str(p) for p in report.unread_pages)
    return (gettext(' Page(s) {pages} have no text layer and could not be read on this server — enter their results yourself.').format(pages=pages))


def _store_document(user, checked):
    document = LabDocument(user=user, original_name=checked.original_name,
                           content_type=checked.content_type, size=len(checked.content),
                           pages=checked.pages, sha256=checked.sha256)
    document.file.save(f'upload.{document.extension}', ContentFile(checked.content), save=False)
    document.save()
    return document


def _apply_local(report, checked):
    try:
        result = ocr.recognise_document(checked.content, checked.content_type, layout=True)
    except (ocr.OCRUnavailable, ocr.OCRFailed) as exc:
        report.recognition_status = (Recognition.UNAVAILABLE if isinstance(exc, ocr.OCRUnavailable)
                                     else Recognition.FAILED)
        report.recognition_message = gettext('{exc} Please enter the results yourself.').format(exc=exc)
        return
    report.recognition_provider = result.engine[:40]
    report.recognised_text, report._text_cut = _keep_text(result.text)
    if not result.lines:
        report.recognition_status = Recognition.NO_TEXT
        report.recognition_message = (gettext('No readable text was found. Try a sharper photo, or enter '
                                      'the results yourself.'))
        return
    parsed = parse_lines(result.lines)
    report.skipped_lines = parsed.skipped[:300]
    report.unread_pages = list(result.unread_pages)
    report.collected_on = _parse_date(parsed.collected_on)
    if not parsed.results:
        report.recognition_status = Recognition.NOTHING_FOUND
        report.recognition_message = ' '.join(parsed.warnings)
        return
    report.recognition_status = Recognition.OK
    report.recognition_message = (gettext('Recognised results are a draft. Compare every row with the '
                                  'document before confirming.'))
    report.save()
    for position, row in enumerate(parsed.results):
        LabResult.objects.create(
            report=report, position=position, name=row.name, value_text=row.value.text[:60],
            unit=row.unit, range_text=row.range.text[:80], source_text=row.source_text,
            name_original=row.name, value_original=row.value.text[:60], unit_original=row.unit,
            range_original=row.range.text[:80],
            recognition_confidence=round(row.confidence, 3), recognition_issues=row.issues,
            was_recognised=True)


def _normalise(text):
    return re.sub(r'\s+', ' ', (text or '').replace('−', '-')).strip().casefold()


def _find(field, haystack):
    """The form in which ``field`` occurs in ``haystack`` as a whole token
    sequence ("4" does not match inside "6.4"), or None. A decimal written
    with the other separator is accepted, but the PRINTED form is returned."""
    field = _normalise(field)
    if not field:
        return None
    for variant in dict.fromkeys((field, field.replace('.', ','), field.replace(',', '.'))):
        match = re.search(rf'(?<![\w.,]){re.escape(variant)}(?![\w.,])', haystack)
        if match:
            return match.group(0)
    return None


NOT_CHECKED = (gettext_lazy('Could not be checked against local text recognition on this server — compare every '
               'field with the document and tick “I compared the AI-only fields”.'))
FIELD_NAMES = {'name': 'test name', 'value_text': 'result', 'unit': 'unit', 'range_text': 'reference range'}


def _same_value(a, b):
    """Same result as printed, allowing only an unambiguous decimal mark swap."""
    if _normalise(a) == _normalise(b):
        return True
    va, vb = parse_value(a), parse_value(b)
    return (va.number is not None and vb.number is not None and va.number == vb.number
            and va.qualifier == vb.qualifier and not va.ambiguous and not vb.ambiguous)


def _same_range(a, b):
    if _normalise(a) == _normalise(b):
        return True
    ra, rb = parse_range(a), parse_range(b)
    return ra.known and rb.known and (ra.low, ra.high, ra.low_inclusive, ra.high_inclusive) == \
        (rb.low, rb.high, rb.low_inclusive, rb.high_inclusive)


def _local_field(row, key):
    return {'name': row.name, 'value_text': row.value.text, 'unit': row.unit, 'range_text': row.range.text}[key]


def ai_row_fields(raw, local=None):
    """Map one AI row without trusting it.

    ``local``: rows parsed from LOCAL recognition of the same document (the
    independent check), or None when no local text exists.

    * Unreadable rows get no values.
    * The AI row is matched to the local row with the SAME test name. Each
      field is compared with the SAME field of that row (a range boundary can
      never confirm a result): equal → kept as printed locally; different →
      dropped, with both readings shown; missing locally → kept but marked
      unverified, so the user must compare it explicitly.
    * Without local text every filled field is unverified.
    """
    ai_source = _clean(raw.get('source_text'), 500)
    issues = [str(x)[:200] for x in (raw.get('issues') or []) if x][:5]
    fields = {'name': _clean(raw.get('name'), 160), 'value_text': _clean(raw.get('value'), 60),
              'unit': _clean(raw.get('unit'), 40), 'range_text': _clean(raw.get('reference_range'), 80)}
    if raw.get('legible') is not True:
        issues.insert(0, gettext('Hard to read — nothing was filled in. Enter this row from the document.'))
        return {**{key: '' for key in fields}, 'source_text': ai_source, 'recognition_issues': issues,
                'ai_unverified_fields': []}
    if local is None:
        issues.insert(0, str(NOT_CHECKED))
        unverified = [FIELD_NAMES[k] for k, v in fields.items() if v]
        return {**fields, 'source_text': ai_source, 'recognition_issues': issues,
                'ai_unverified_fields': unverified}
    key = _normalise(fields['name'])
    candidates = [r for r in local if r.name and _normalise(r.name) == key]
    if not candidates:
        issues.insert(0, gettext('This test name was not found by local text recognition, so no values were '
                         'filled in. Enter the row from the document.'))
        return {'name': fields['name'], 'value_text': '', 'unit': '', 'range_text': '', 'source_text': '',
                'recognition_issues': issues, 'ai_unverified_fields': ['test name']}
    compare_field = {'value_text': _same_value, 'unit': lambda a, b: _normalise(a) == _normalise(b),
                     'range_text': _same_range}
    row = max(candidates, key=lambda r: sum(bool(fields[k]) and fn(fields[k], _local_field(r, k))
                                            for k, fn in compare_field.items()))
    if len(candidates) > 1:
        issues.append(gettext('This test name appears more than once in the document — check that this row is the '
                      'right one.'))
    unverified = []
    for k, same in compare_field.items():
        ai_value, local_value = fields[k], _local_field(row, k)
        if not ai_value:
            continue
        if not local_value:
            unverified.append(FIELD_NAMES[k])
            issues.append(gettext('The {value} was read only by the AI; local recognition did not read it.').format(value=FIELD_NAMES[k]))
        elif same(ai_value, local_value):
            fields[k] = local_value            # keep the printed form
        else:
            fields[k] = ''
            issues.append(gettext('AI and local recognition read the {value} differently (“{value2}” and “{value3}”), so it was left empty. Enter it from the document.').format(value=FIELD_NAMES[k], value2=ai_value[:30], value3=local_value[:30]))
    if not fields['range_text'] and not row.range.text:
        issues.append(gettext('No reference range was printed for this row.'))
    return {**fields, 'source_text': row.source_text[:500], 'recognition_issues': issues,
            'ai_unverified_fields': unverified}


def _local_text(checked):
    """Independent local recognition of the same document, or None."""
    try:
        return ocr.recognise_document(checked.content, checked.content_type, layout=True)
    except (ocr.OCRUnavailable, ocr.OCRFailed):
        return None


def _date_printed(day, text):
    if day is None:
        return False
    forms = {f'{day.day:02d}.{day.month:02d}.{day.year}', f'{day.day}.{day.month}.{day.year}',
             f'{day.day:02d}/{day.month:02d}/{day.year}', f'{day.day}/{day.month}/{day.year}',
             f'{day.day:02d}-{day.month:02d}-{day.year}', day.isoformat(),
             f'{day.month:02d}/{day.day:02d}/{day.year}', f'{day.month}/{day.day}/{day.year}'}
    return any(form in text for form in forms)


def _apply_ai(report, checked, consent):
    try:
        if consent:
            claude_client.check_rate_limit(report.user)
        result = lab_ai.extract_results(checked.content, checked.content_type, consent=consent)
    except lab_ai.AIConsentRequired as exc:
        report.recognition_message = str(exc)
        return
    except (lab_ai.AIUnavailable, lab_ai.AIFailed) as exc:
        report.recognition_status = (Recognition.UNAVAILABLE if isinstance(exc, lab_ai.AIUnavailable)
                                     else Recognition.FAILED)
        report.recognition_message = gettext('{exc} Please enter the results yourself.').format(exc=exc)
        return
    data = result.data
    local = _local_text(checked)
    local_rows = parse_lines(local.lines).results if local and local.lines else None
    rows_text = local_rows
    full_text = _normalise(local.text) if rows_text else ''
    report.recognition_provider = f'{result.provider}:{result.model}'[:40]
    lab_name = _clean(data.get('lab_name'), 160)
    report.lab_name = lab_name if rows_text and _find(lab_name, full_text) else ''
    day = _parse_date(data.get('collected_on'))
    report.collected_on = day if rows_text and _date_printed(day, local.text) else None
    rows = [r for r in (data.get('rows') or []) if isinstance(r, dict)]
    if local is not None:
        report.recognised_text, report._text_cut = _keep_text(local.text)
        report.unread_pages = list(local.unread_pages)
    else:
        report.recognised_text = '\n'.join(_clean(r.get('source_text'), 500) for r in rows)[:MAX_RECOGNISED_TEXT]
    if not rows:
        report.recognition_status = Recognition.NOTHING_FOUND
        report.recognition_message = (gettext('No results could be reliably recognised. Please enter them '
                                      'yourself while looking at the document.'))
        return
    report.recognition_status = Recognition.OK
    report.recognition_message = (gettext('AI output is a draft. ') + (
        gettext('Each field was compared with the same field read by local text recognition; conflicting fields '
        'were left empty and AI-only fields are marked. ') if rows_text else gettext('Local text recognition is not available here, so the AI output '
        'could not be checked independently. ')) + gettext('Compare every row with the document before confirming.'))
    report.save()
    for position, raw in enumerate(rows):
        fields = ai_row_fields(raw, local_rows)
        LabResult.objects.create(report=report, position=position, was_recognised=True,
                                 name_original=fields['name'], value_original=fields['value_text'],
                                 unit_original=fields['unit'], range_original=fields['range_text'], **fields)


def create_from_upload(user, checked, method, *, ai_consent=False, request=None):
    """Store the document, run the chosen recognition, return a DRAFT report.
    Not one transaction: OCR must not hold the SQLite write lock."""
    if method not in METHODS:
        raise ValueError(gettext('Unknown recognition method'))
    source = {METHOD_LOCAL: LabReport.Source.LOCAL_OCR, METHOD_AI: LabReport.Source.AI,
              METHOD_NONE: LabReport.Source.DOCUMENT_ONLY}[method]
    document = _store_document(user, checked)
    try:
        report = LabReport.objects.create(user=user, document=document, source=source)
    except Exception:
        document.delete()  # never leave an orphaned medical document
        raise
    log_action(AuditLog.Action.LAB_REPORT_UPLOAD, request=request, user=user, report_id=report.pk,
               content_type=checked.content_type, pages=checked.pages)
    if method == METHOD_LOCAL:
        _apply_local(report, checked)
    elif method == METHOD_AI:
        if ai_consent:
            report.ai_consent_at = timezone.now()
            log_action(AuditLog.Action.AI_CONSENT, request=request, user=user, report_id=report.pk,
                       provider=claude_client.provider_label(), purpose='lab_report_recognition')
        _apply_ai(report, checked, ai_consent)
    else:
        report.recognition_message = gettext('Document saved. Enter the results while looking at it.')
    notes = (str(TEXT_CUT_NOTE) if getattr(report, '_text_cut', False) else '') + report.recognition_message \
        + _unread_note(report)
    report.recognition_message = notes[:500]
    report.save()
    if method != METHOD_NONE:
        log_action(AuditLog.Action.LAB_REPORT_RECOGNISE, request=request, user=user,
                   report_id=report.pk, method=method, result=report.recognition_status,
                   rows=report.results.count())
    return report


def create_manual(user, request=None):
    report = LabReport.objects.create(user=user, source=LabReport.Source.MANUAL)
    log_action(AuditLog.Action.LAB_REPORT_CREATE, request=request, user=user, report_id=report.pk)
    return report


# ------------------------------------------------------------------ review / confirm

def confirmation_problems(report, results=None):
    results = list(report.results.all()) if results is None else results
    problems = []
    if not results:
        problems.append(gettext('Add at least one result.'))
    for index, item in enumerate(results, start=1):
        label = item.name or gettext('Row {index}').format(index=index)
        if not item.name:
            problems.append(gettext('Row {index}: enter the test name.').format(index=index))
        if not item.value_text:
            problems.append(gettext('{label}: enter the result.').format(label=label))
        if item.value_text and parse_value(item.value_text, report.number_format).ambiguous:
            problems.append(gettext("{label}: “{value_text}” can be read in two ways — choose the report's number format or rewrite the number.").format(label=label, value_text=item.value_text))
        if item.range_text and parse_range(item.range_text, report.number_format).ambiguous:
            problems.append(gettext("{label}: the range “{range_text}” contains a number that can be read in two ways — choose the report's number format or rewrite the range.").format(label=label, range_text=item.range_text))
        if item.ai_unverified_fields and not item.ai_fields_checked:
            problems.append(gettext('{label}: the AI-read {join} could not be checked against local text recognition — compare them with the document and tick “I compared the AI-only fields”.').format(label=label, join=", ".join(item.ai_unverified_fields)))
        if not item.verified:
            problems.append(gettext('{label}: tick “I checked this against the document”.').format(label=label))
    return problems


def _confirmed_analyte_for(user, name, unit):
    """A grouping the user has ALREADY confirmed for this exact name and unit:
    a test they created/approved, or a name they combined into a test with the
    same unit. Otherwise None — new groupings always need the user."""
    nkey, ukey = name_key(name), unit_key(unit)
    merge = (LabAnalyteMerge.objects.filter(user=user, source_name_key=nkey, source_unit_key=ukey,
                                            undone_at__isnull=True).select_related('target').first())
    if merge is not None and merge.target.unit_key == ukey:
        return merge.target
    return LabAnalyte.objects.filter(user=user, name_key=nkey, unit_key=ukey,
                                     confirmed_at__isnull=False).first()


def _link_analytes(report):
    for item in report.results.all():
        if not item.name:
            continue
        analyte = _confirmed_analyte_for(report.user, item.name, item.unit)
        if analyte is None:
            continue   # waits for the user's decision (see pending_grouping)
        if item.analyte_id != analyte.pk:
            LabResult.objects.filter(pk=item.pk).update(analyte=analyte)


# ------------------------------------------------------------------ history

SNAPSHOT_FIELDS = ('title', 'lab_name', 'collected_on', 'notes', 'number_format')
RESULT_FIELDS = ('name', 'value_text', 'unit', 'range_text', 'verified', 'ai_fields_checked')


def snapshot(report_pk):
    """The report as stored in the database (not an in-memory, half-edited object)."""
    report = LabReport.objects.get(pk=report_pk)
    data = {f: (str(getattr(report, f)) if getattr(report, f) is not None else None) for f in SNAPSHOT_FIELDS}
    data['status'] = report.status
    data['results'] = [{'id': r.pk, **{f: getattr(r, f) for f in RESULT_FIELDS}, 'flag': r.flag}
                       for r in report.results.all()]
    return data


FIELD_LABELS = {'title': gettext_lazy('Report name'), 'lab_name': gettext_lazy('Laboratory'), 'collected_on': gettext_lazy('Collection date'),
                'notes': gettext_lazy('Notes'), 'number_format': gettext_lazy('Number format'), 'ai_fields_checked': gettext_lazy('AI-only fields compared'),
                'name': gettext_lazy('Test name'), 'value_text': gettext_lazy('Result'), 'unit': gettext_lazy('Unit'),
                'range_text': gettext_lazy("Lab's range"), 'verified': gettext_lazy('Checked against document'), 'removed': gettext_lazy('Row removed'),
                'added': gettext_lazy('Row added')}


def diff_snapshots(before, after):
    """List of {'item', 'field', 'old', 'new'} — for the user's own history."""
    changes = []
    for f in SNAPSHOT_FIELDS:
        if before.get(f) != after.get(f):
            changes.append({'item': gettext('Report'), 'field': f, 'label': str(FIELD_LABELS[f]), 'old': before.get(f),
                            'new': after.get(f)})
    old_rows = {r['id']: r for r in before.get('results', [])}
    new_rows = {r['id']: r for r in after.get('results', [])}
    for rid, row in old_rows.items():
        if rid not in new_rows:
            changes.append({'item': row['name'] or gettext('Row {rid}').format(rid=rid), 'field': 'removed', 'label': str(FIELD_LABELS['removed']),
                            'old': row['value_text'], 'new': None})
            continue
        for f in RESULT_FIELDS:
            if row[f] != new_rows[rid][f]:
                changes.append({'item': new_rows[rid]['name'] or row['name'] or gettext('Row {rid}').format(rid=rid), 'field': f,
                                'label': str(FIELD_LABELS[f]), 'old': row[f], 'new': new_rows[rid][f]})
    for rid, row in new_rows.items():
        if rid not in old_rows:
            changes.append({'item': row['name'] or gettext('Row {rid}').format(rid=rid), 'field': 'added', 'label': str(FIELD_LABELS['added']),
                            'old': None, 'new': row['value_text']})
    return changes


def _add_version(report, kind, data, changes=None):
    last = report.versions.order_by('-number').first()
    return LabReportVersion.objects.create(report=report, user=report.user, kind=kind,
                                           number=(last.number + 1) if last else 1,
                                           snapshot=data, changes=changes or [])


@transaction.atomic
def confirm(report, request=None):
    """Only the user can confirm; never called automatically."""
    problems = confirmation_problems(report)
    if problems:
        return problems
    _link_analytes(report)
    report.status = LabReport.Status.CONFIRMED
    report.confirmed_at = timezone.now()
    report.save(update_fields=['status', 'confirmed_at', 'updated_at'])
    _add_version(report, LabReportVersion.Kind.CONFIRMED, snapshot(report.pk))
    log_action(AuditLog.Action.LAB_REPORT_CONFIRM, request=request, user=report.user,
               report_id=report.pk, rows=report.results.count())
    return []


def mark_edited(report, request=None, changed=None, before=None):
    """Any edit returns a confirmed report to draft — it leaves trends until re-confirmed.

    ``before`` is :func:`snapshot` taken before the edit. Edits of a confirmed
    report are kept in its version history (old and new values). The audit
    log gets field names and counts only — never values or test names."""
    changes = diff_snapshots(before, snapshot(report.pk)) if before else []
    if before is not None and not changes:
        return []
    was_confirmed = (before or {}).get('status') == LabReport.Status.CONFIRMED or report.is_confirmed
    if report.status == LabReport.Status.CONFIRMED:
        report.status = LabReport.Status.DRAFT
        report.confirmed_at = None
        report.save(update_fields=['status', 'confirmed_at', 'updated_at'])
    if was_confirmed and changes:
        _add_version(report, LabReportVersion.Kind.EDITED, snapshot(report.pk), changes)
    meta = {}
    if changes:
        meta = {'fields': sorted({c['field'] for c in changes}),
                'rows_changed': len({c['item'] for c in changes if c['item'] != 'Report'})}
    elif changed:
        meta = {'fields': changed}
    log_action(AuditLog.Action.LAB_REPORT_UPDATE, request=request, user=report.user,
               report_id=report.pk, after_confirmation=was_confirmed, **meta)
    return changes


@transaction.atomic
def delete_document(report, request=None):
    document = report.document
    if document is None:
        return False
    report.document = None
    report.recognised_text = ''
    report.skipped_lines = []
    report.save(update_fields=['document', 'recognised_text', 'skipped_lines', 'updated_at'])
    report.results.update(source_text='')
    document.delete()  # post_delete removes the file
    log_action(AuditLog.Action.LAB_REPORT_UPDATE, request=request, user=report.user,
               report_id=report.pk, document_deleted=True)
    return True


@transaction.atomic
def delete_report(report, request=None):
    document, pk, user = report.document, report.pk, report.user
    report.delete()
    if document is not None:
        document.delete()
    log_action(AuditLog.Action.LAB_REPORT_DELETE, request=request, user=user, report_id=pk)


# ------------------------------------------------------------------ trends & comparison

def confirmed_results(user):
    """The only results used for trends and comparisons."""
    return (LabResult.objects.filter(report__user=user, report__status=LabReport.Status.CONFIRMED,
                                     verified=True)
            .select_related('report', 'analyte'))


def analytes_with_data(user):
    rows = {}
    for item in confirmed_results(user).exclude(analyte=None).order_by('report__collected_on'):
        rows.setdefault(item.analyte_id, {'analyte': item.analyte, 'count': 0, 'last': None})
        rows[item.analyte_id]['count'] += 1
        rows[item.analyte_id]['last'] = item
    return sorted(rows.values(), key=lambda r: r['analyte'].name.casefold())


def series(user, analyte):
    points = []
    for item in confirmed_results(user).filter(analyte=analyte).order_by('report__collected_on',
                                                                        'report__created_at'):
        day = item.report.date
        points.append({
            'date': day.isoformat() if day else None, 'report_id': item.report_id, 'result_id': item.pk,
            'name': item.name,
            'value': float(item.value_number) if item.value_number is not None else None,
            'value_text': item.value_text, 'qualifier': item.value_qualifier, 'unit': item.unit,
            'range_text': item.range_text,
            'range_low': float(item.range_low) if item.range_low is not None else None,
            'range_high': float(item.range_high) if item.range_high is not None else None,
            'flag': item.flag, 'lab': item.report.lab_name,
        })
    return points


def compare_reports(user, first, second):
    """Rows matched by analyte (same name and unit, or merged by the user)."""
    a = {r.analyte_id: r for r in confirmed_results(user).filter(report=first).exclude(analyte=None)}
    b = {r.analyte_id: r for r in confirmed_results(user).filter(report=second).exclude(analyte=None)}
    rows = []
    for analyte_id in sorted(set(a) | set(b), key=lambda i: (a.get(i) or b.get(i)).analyte.name.casefold()):
        ra, rb = a.get(analyte_id), b.get(analyte_id)
        change = None
        if ra and rb and ra.value_number is not None and rb.value_number is not None \
                and not ra.value_qualifier and not rb.value_qualifier and unit_key(ra.unit) == unit_key(rb.unit):
            change = rb.value_number - ra.value_number
        rows.append({'analyte': (ra or rb).analyte, 'first': ra, 'second': rb, 'change': change,
                     'range_differs': bool(ra and rb and ra.range_text != rb.range_text)})
    return rows


# ------------------------------------------------------------------ explicit grouping

def pending_grouping(user, report=None):
    """Confirmed, checked results that are not yet in any test's history."""
    qs = confirmed_results(user).filter(analyte__isnull=True).exclude(name='')
    return qs.filter(report=report) if report is not None else qs


def grouping_options(user, result):
    """Existing tests the result could join: exactly the same unit only."""
    return LabAnalyte.objects.filter(user=user, unit_key=unit_key(result.unit)).order_by('name')


def _own_pending(user, result):
    if result.report.user_id != user.pk or not result.report.is_confirmed or not result.verified:
        raise ValueError(gettext('Only your own confirmed results can be added to a history.'))


@transaction.atomic
def track_as_new(user, result, request=None):
    """The user says: this is its own test. Remembered for later reports with
    the same name and unit."""
    _own_pending(user, result)
    analyte, created = LabAnalyte.objects.get_or_create(
        user=user, name_key=name_key(result.name), unit_key=unit_key(result.unit),
        defaults={'name': result.name, 'unit': result.unit, 'confirmed_at': timezone.now()})
    if analyte.confirmed_at is None:
        analyte.confirmed_at = timezone.now()
        analyte.save(update_fields=['confirmed_at'])
    LabResult.objects.filter(pk=result.pk).update(analyte=analyte)
    log_action(AuditLog.Action.LAB_RESULT_GROUP, request=request, user=user, kind='track_new',
               analyte=analyte.pk, result=result.pk)
    return analyte


@transaction.atomic
def assign_to(user, result, analyte, request=None):
    """The user says: this result is the same test as ``analyte`` (same unit
    only). A different name is remembered as a reversible combination."""
    _own_pending(user, result)
    if analyte.user_id != user.pk:
        raise ValueError(gettext('Choose one of your own tests.'))
    if unit_key(result.unit) != analyte.unit_key:
        raise ValueError(gettext('Results with a different unit cannot join this test. MY HEALTH does not convert units.'))
    if analyte.confirmed_at is None:
        analyte.confirmed_at = timezone.now()
        analyte.save(update_fields=['confirmed_at'])
    nkey = name_key(result.name)
    if nkey != analyte.name_key and not LabAnalyteMerge.objects.filter(
            user=user, target=analyte, source_name_key=nkey, source_unit_key=analyte.unit_key,
            undone_at__isnull=True).exists():
        LabAnalyteMerge.objects.create(user=user, target=analyte, source_name=result.name,
                                       source_unit=result.unit, source_name_key=nkey,
                                       source_unit_key=analyte.unit_key)
    LabResult.objects.filter(pk=result.pk).update(analyte=analyte)
    log_action(AuditLog.Action.LAB_RESULT_GROUP, request=request, user=user, kind='assign',
               analyte=analyte.pk, result=result.pk)
    return analyte


def ungroup(user, result, request=None):
    """Take one result out of a test's history again (the result is kept)."""
    if result.report.user_id != user.pk:
        raise ValueError(gettext('Not your result.'))
    LabResult.objects.filter(pk=result.pk).update(analyte=None)
    log_action(AuditLog.Action.LAB_RESULT_GROUP, request=request, user=user, kind='ungroup',
               result=result.pk)


def merge_candidates(user, analyte):
    """Other tests of this user with exactly the same unit."""
    return (LabAnalyte.objects.filter(user=user, unit_key=analyte.unit_key).exclude(pk=analyte.pk)
            .filter(results__isnull=False).distinct())


@transaction.atomic
def merge_analytes(user, source, target, request=None):
    """Show ``source`` together with ``target`` — an explicit user decision,
    only for identical units. Remembered for future reports; can be undone."""
    if source.user_id != user.pk or target.user_id != user.pk or source.pk == target.pk:
        raise ValueError(gettext('Choose two different tests of your own.'))
    if source.unit_key != target.unit_key:
        raise ValueError(gettext('Tests with different units cannot be combined. MY HEALTH does not convert units.'))
    source_id = source.pk
    merge = LabAnalyteMerge.objects.create(user=user, target=target, source_name=source.name,
                                           source_unit=source.unit, source_name_key=source.name_key,
                                           source_unit_key=source.unit_key)
    # Names previously merged into the source now point at the target.
    LabAnalyteMerge.objects.filter(user=user, target=source).update(target=target)
    LabResult.objects.filter(analyte=source).update(analyte=target)
    source.delete()
    log_action(AuditLog.Action.LAB_ANALYTE_MERGE, request=request, user=user,
               source=source_id, target=target.pk, merge=merge.pk)
    return merge


@transaction.atomic
def undo_merge(user, merge, request=None):
    """Separate a merged name again: its results get their own test back."""
    if merge.user_id != user.pk or not merge.is_active:
        raise ValueError(gettext('This combination is not active.'))
    merge.undone_at = timezone.now()
    merge.save(update_fields=['undone_at'])
    restored, _ = LabAnalyte.objects.get_or_create(
        user=user, name_key=merge.source_name_key, unit_key=merge.source_unit_key,
        defaults={'name': merge.source_name, 'unit': merge.source_unit, 'confirmed_at': timezone.now()})
    moved = [r.pk for r in LabResult.objects.filter(analyte=merge.target)
             if name_key(r.name) == merge.source_name_key and unit_key(r.unit) == merge.source_unit_key]
    LabResult.objects.filter(pk__in=moved).update(analyte=restored)
    log_action(AuditLog.Action.LAB_ANALYTE_UNMERGE, request=request, user=user,
               merge=merge.pk, target=merge.target_id, restored=restored.pk, rows=len(moved))
    return restored


# ------------------------------------------------------------------ AI explanation

def explainable_results(report):
    return list(report.results.filter(verified=True).exclude(name='').order_by('position', 'id'))


def results_fingerprint(results):
    rows = sorted([r.pk, r.name, r.value_text, r.unit, r.range_text, r.flag] for r in results)
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def explain(report, *, consent, request=None):
    """Create a LabExplanation for a CONFIRMED report (explicit consent required).
    Stores catalog ids only; the text shown is rendered from the catalog."""
    if not report.is_confirmed:
        raise ValueError(gettext('Only confirmed results can be explained.'))
    results = explainable_results(report)
    if not results:
        raise ValueError(gettext('There are no confirmed results to explain.'))
    if not consent:
        raise lab_ai.AIConsentRequired(gettext('Please agree to send these results to the AI service.'))
    now = timezone.now()
    fingerprint = results_fingerprint(results)
    log_action(AuditLog.Action.AI_CONSENT, request=request, user=report.user, report_id=report.pk,
               provider=claude_client.provider_label(), purpose='lab_explanation')
    try:
        claude_client.check_rate_limit(report.user)
        result = lab_ai.explain_results(results, consent=True)
    except (lab_ai.AIUnavailable, lab_ai.AIFailed) as exc:
        explanation = LabExplanation.objects.create(report=report, user=report.user, consent_at=now,
                                                    status=LabExplanation.Status.FAILED, message=str(exc)[:300],
                                                    fingerprint=fingerprint,
                                                    catalog_version=lab_catalog.CATALOG_VERSION)
        log_action(AuditLog.Action.LAB_EXPLANATION, request=request, user=report.user,
                   report_id=report.pk, status='failed')
        return explanation
    decisions = {(m.name_key, m.unit_key, m.catalog_id): m.accepted
                 for m in LabCatalogMatch.objects.filter(user=report.user)}
    accepted, missing = lab_ai.validate_explanation(result.data, results, decisions)
    if not accepted:
        status = LabExplanation.Status.REJECTED
        message = (gettext('No reviewed description could be safely matched to these results, so nothing is '
                   'shown.'))
    elif missing or any(i['match'] == 'ai_pending' for i in accepted):
        status = LabExplanation.Status.PARTIAL
        parts = []
        if missing:
            parts.append(gettext('{missing} result(s) have no description: MY HEALTH has no reviewed description that safely matches them.').format(missing=missing))
        pending = sum(1 for i in accepted if i['match'] == 'ai_pending')
        if pending:
            parts.append(gettext('{pending} AI suggestion(s) need your confirmation before a description is shown.').format(pending=pending))
        message = ' '.join(parts)
    else:
        status, message = LabExplanation.Status.SHOWN, ''
    explanation = LabExplanation.objects.create(
        report=report, user=report.user, consent_at=now, status=status, model=result.model,
        items=accepted, rejected_count=missing, message=message, fingerprint=fingerprint,
        catalog_version=lab_catalog.CATALOG_VERSION)
    log_action(AuditLog.Action.LAB_EXPLANATION, request=request, user=report.user,
               report_id=report.pk, status=status, shown=len(accepted), rejected=missing)
    return explanation


@transaction.atomic
def decide_match(user, report, result_id, accept, request=None):
    """The user accepts or rejects an AI-suggested catalog entry for one result.
    The decision is remembered for this exact test name and unit."""
    explanation = report.explanations.first()
    if report.user_id != user.pk or explanation is None:
        raise ValueError(gettext('There is no suggestion to confirm.'))
    if render_explanation(report, explanation)['state'] != 'current':
        raise ValueError(gettext('Your results changed after this suggestion was made. Ask for a new one.'))
    items = list(explanation.items or [])
    item = next((i for i in items if isinstance(i, dict) and i.get('result_id') == result_id
                 and i.get('match') == 'ai_pending'), None)
    result = report.results.filter(pk=result_id).first()
    if item is None or result is None:
        raise ValueError(gettext('There is no suggestion to confirm for this result.'))
    LabCatalogMatch.objects.update_or_create(
        user=user, name_key=name_key(result.name), unit_key=unit_key(result.unit),
        catalog_id=item['catalog_id'], defaults={'name': result.name, 'accepted': bool(accept)})
    if accept:
        item['match'] = 'user'
    else:
        items.remove(item)
        explanation.rejected_count += 1
    explanation.items = items
    explanation.save(update_fields=['items', 'rejected_count'])
    log_action(AuditLog.Action.LAB_CATALOG_MATCH, request=request, user=user, report_id=report.pk,
               decision='accepted' if accept else 'rejected')
    return explanation


def render_explanation(report, explanation=None):
    """What may be shown for the latest explanation of a report.

    state: 'none' | 'stale' (results changed since; nothing shown) | 'failed'
    | 'current'. Items are built from the catalog and fixed templates only."""
    explanation = explanation if explanation is not None else report.explanations.first()
    if explanation is None:
        return {'state': 'none', 'items': [], 'explanation': None}
    results = explainable_results(report)
    if not report.is_confirmed or not explanation.fingerprint \
            or explanation.fingerprint != results_fingerprint(results):
        return {'state': 'stale', 'items': [], 'explanation': explanation,
                'message': gettext('Your results changed after this explanation was made, so it is no longer '
                           'shown. You can ask for a new one.')}
    if explanation.status == LabExplanation.Status.FAILED:
        return {'state': 'failed', 'items': [], 'explanation': explanation, 'message': explanation.message}
    by_id = {r.pk: r for r in results}
    items = []
    for item in explanation.items if isinstance(explanation.items, list) else []:
        if not isinstance(item, dict):
            continue
        result = by_id.get(item.get('result_id'))
        entry = lab_catalog.BY_ID.get(item.get('catalog_id'))
        match = item.get('match')
        if result is None or entry is None or not lab_catalog.unit_fits(entry, result.unit):
            continue
        base = {'result_id': result.pk, 'name': result.name, 'value_text': result.value_text,
                'unit': result.unit, 'flag': result.flag}
        if match in ('name', 'user'):
            items.append({**base, 'pending': False, **lab_catalog.render(entry, result.flag, match=match)})
        elif match == 'ai_pending':
            # Suggestion only: no description until the user confirms it.
            items.append({**base, 'pending': True, 'catalog_id': entry.id, 'catalog_name': entry.name,
                          'match': match})
    return {'state': 'current', 'items': items, 'explanation': explanation,
            'message': explanation.message}


ZERO = Decimal('0')
__all__ = ['parse_value', 'parse_range']
