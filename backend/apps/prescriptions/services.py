"""Prescription workflows shared by the web views and the REST API."""

import datetime
import logging
import re

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.ai_assistant.services import claude_client, ocr, prescription_ai
from apps.core.audit import log_action
from apps.core.models import AuditLog

from .models import Prescription, PrescriptionDocument, PrescriptionItem
from .parser import parse_lines
from django.utils.translation import gettext

logger = logging.getLogger(__name__)

METHOD_LOCAL = 'local'
METHOD_AI = 'ai'
METHOD_NONE = 'none'
METHODS = (METHOD_LOCAL, METHOD_AI, METHOD_NONE)

Recognition = Prescription.Recognition
VALID_FORMS = set(PrescriptionItem.Form.values)


def scanner_status():
    return {
        'local_ocr': ocr.status(),
        'ai': prescription_ai.status(),
    }


def local_method_problem(checked, status=None):
    """Why local recognition cannot read this upload here, or None.

    PDFs are always accepted (a text layer is read exactly; a scanned PDF
    without an engine ends as a draft with a clear message)."""
    status = status or scanner_status()
    if checked.content_type != 'application/pdf' and not status['local_ocr']['images']:
        return (gettext('Photos cannot be read on this server: no text recognition engine is installed. '
                'Upload a PDF that contains text, or choose “Just save the document” and type '
                'the medicines yourself.'))
    return None


def _clean(value, limit):
    return (value or '').strip()[:limit]


def _parse_date(value):
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _store_document(user, checked):
    document = PrescriptionDocument(
        user=user, original_name=checked.original_name, content_type=checked.content_type,
        size=len(checked.content), pages=checked.pages, sha256=checked.sha256,
    )
    document.file.save(f'upload.{document.extension}', ContentFile(checked.content), save=False)
    document.save()
    return document


def _apply_local(prescription, checked):
    try:
        result = ocr.recognise_document(checked.content, checked.content_type)
    except ocr.OCRUnavailable as exc:
        prescription.recognition_status = Recognition.UNAVAILABLE
        prescription.recognition_message = str(exc) + gettext(' Please enter the medicines yourself.')
        return
    except ocr.OCRFailed as exc:
        prescription.recognition_status = Recognition.FAILED
        prescription.recognition_message = str(exc) + gettext(' Please enter the medicines yourself.')
        return

    prescription.recognition_provider = result.engine
    prescription.recognised_text = result.text[:20000]
    if not result.lines:
        prescription.recognition_status = Recognition.NO_TEXT
        prescription.recognition_message = (gettext('No readable text was found. Try a sharper, well-lit photo, '
                                            'or enter the medicines yourself.'))
        return

    parsed = parse_lines([(line.text, line.confidence) for line in result.lines])
    prescription.doctor_name = parsed.doctor_name
    prescription.issued_on = _parse_date(parsed.issued_on)
    if not parsed.items:
        prescription.recognition_status = Recognition.NOTHING_FOUND
        prescription.recognition_message = ' '.join(parsed.warnings)
        return
    prescription.recognition_status = Recognition.OK
    prescription.recognition_message = (gettext('Recognised text is a draft. Compare every line with the '
                                        'document before confirming.'))
    prescription.save()
    for position, item in enumerate(parsed.items):
        PrescriptionItem.objects.create(
            prescription=prescription, position=position,
            medicine_name=item.medicine_name[:160], strength=item.strength[:60],
            form=item.form, instructions=item.instructions[:300],
            source_text=item.source_text, recognition_confidence=round(item.confidence, 3),
            recognition_issues=item.issues, was_recognised=True,
        )


def _apply_ai(prescription, checked, consent):
    try:
        if consent:
            claude_client.check_rate_limit(prescription.user)
        result = prescription_ai.extract_prescription(checked.content, checked.content_type,
                                                      consent=consent)
    except prescription_ai.AIConsentRequired as exc:
        prescription.recognition_status = Recognition.NOT_RUN
        prescription.recognition_message = str(exc)
        return
    except prescription_ai.AIUnavailable as exc:
        prescription.recognition_status = Recognition.UNAVAILABLE
        prescription.recognition_message = str(exc) + gettext(' Please enter the medicines yourself.')
        return
    except prescription_ai.AIFailed as exc:
        prescription.recognition_status = Recognition.FAILED
        prescription.recognition_message = str(exc) + gettext(' Please enter the medicines yourself.')
        return

    data = result.data
    prescription.recognition_provider = f'{result.provider}:{result.model}'
    prescription.doctor_name = _clean(data.get('doctor_name'), 120)
    prescription.clinic_name = _clean(data.get('clinic_name'), 160)
    prescription.issued_on = _parse_date(data.get('issued_on'))
    items = data.get('items') or []
    prescription.recognised_text = '\n'.join(_clean(i.get('source_text'), 500) for i in items)[:20000]
    if not items:
        prescription.recognition_status = Recognition.NOTHING_FOUND
        prescription.recognition_message = (gettext('No medicines could be reliably recognised. Please enter '
                                            'them yourself while looking at the document.'))
        return
    prescription.recognition_status = Recognition.OK
    prescription.recognition_message = (gettext('AI output is a draft. Compare every line with the document '
                                        'before confirming.'))
    prescription.save()
    for position, raw in enumerate(items):
        if not isinstance(raw, dict):
            continue
        item = ai_item_fields(raw)
        PrescriptionItem.objects.create(prescription=prescription, position=position,
                                        recognition_confidence=None, was_recognised=True, **item)


def _normalise(text):
    return re.sub(r'\s+', ' ', (text or '').replace(',', '.')).strip().lower()


def ai_item_fields(raw):
    """Map one AI item to model fields without trusting it blindly.

    * An item the model marked as not clearly legible gets NO prefilled
      values — only the text it read, for the user to compare.
    * A name, strength or instructions that do not appear in the text the
      model itself quoted (``source_text``) is treated as invented: the field
      is left empty and the user is told to enter it.
    """
    source_text = _clean(raw.get('source_text'), 500)
    issues = [str(x)[:200] for x in (raw.get('issues') or []) if x][:5]
    fields = {
        'medicine_name': _clean(raw.get('medicine_name'), 160),
        'strength': _clean(raw.get('strength'), 60),
        'instructions': _clean(raw.get('instructions'), 300),
        'quantity': _clean(raw.get('quantity'), 60),
        'duration': _clean(raw.get('duration'), 60),
    }
    form = (raw.get('form') or '').strip().lower()
    form = form if form in VALID_FORMS else ('other' if form else '')

    if raw.get('legible') is not True:
        issues.insert(0, gettext('Hard to read — nothing was filled in. Enter this medicine from the document.'))
        fields = {key: '' for key in fields}
        form = ''
    else:
        haystack = _normalise(source_text)
        labels = {'medicine_name': 'name', 'strength': 'strength', 'instructions': 'instructions'}
        for key, label in labels.items():
            if fields[key] and _normalise(fields[key]) not in haystack:
                fields[key] = ''
                issues.append(gettext('The {label} could not be matched to the text that was read — enter it from the document.').format(label=label))
    return {**fields, 'form': form, 'source_text': source_text, 'recognition_issues': issues,
            'verified': False}


def create_from_upload(user, checked, method, *, ai_consent=False, request=None):
    """Store the checked upload, run the chosen recognition and return a draft.

    Deliberately not one big transaction: recognition can take a while and
    must not hold an SQLite write lock for other users meanwhile.
    """
    if method not in METHODS:
        raise ValueError(gettext('Unknown recognition method'))
    source = {METHOD_LOCAL: Prescription.Source.LOCAL_OCR, METHOD_AI: Prescription.Source.AI,
              METHOD_NONE: Prescription.Source.DOCUMENT_ONLY}[method]
    document = _store_document(user, checked)
    try:
        prescription = Prescription.objects.create(user=user, document=document, source=source)
    except Exception:
        # Never leave an orphaned medical document on disk.
        document.delete()  # the post_delete signal removes the file
        raise
    log_action(AuditLog.Action.PRESCRIPTION_UPLOAD, request=request, user=user,
               prescription_id=prescription.pk, content_type=checked.content_type,
               pages=checked.pages)

    if method == METHOD_LOCAL:
        _apply_local(prescription, checked)
    elif method == METHOD_AI:
        if ai_consent:
            prescription.ai_consent_at = timezone.now()
            log_action(AuditLog.Action.AI_CONSENT, request=request, user=user,
                       prescription_id=prescription.pk, provider=claude_client.provider_label())
        _apply_ai(prescription, checked, ai_consent)
    else:
        prescription.recognition_message = gettext('Document saved. Enter the medicines while looking at it.')

    prescription.save()
    if method != METHOD_NONE:
        log_action(AuditLog.Action.PRESCRIPTION_RECOGNISE, request=request, user=user,
                   prescription_id=prescription.pk, method=method,
                   result=prescription.recognition_status, items=prescription.items.count())
    return prescription


def create_manual(user, request=None):
    prescription = Prescription.objects.create(user=user, source=Prescription.Source.MANUAL)
    log_action(AuditLog.Action.PRESCRIPTION_CREATE, request=request, user=user,
               prescription_id=prescription.pk)
    return prescription


def confirmation_problems(prescription, items=None):
    """Reasons a prescription cannot be confirmed yet (empty list = OK)."""
    items = list(prescription.items.all()) if items is None else items
    problems = []
    if not items:
        problems.append(gettext('Add at least one medicine.'))
    for index, item in enumerate(items, start=1):
        label = item.medicine_name or gettext('Medicine {index}').format(index=index)
        if not item.medicine_name:
            problems.append(gettext('Medicine {index}: enter the medicine name.').format(index=index))
        if not item.verified:
            problems.append(gettext('{label}: tick “I checked this against the document”.').format(label=label))
    return problems


def confirm(prescription, request=None):
    problems = confirmation_problems(prescription)
    if problems:
        return problems
    prescription.status = Prescription.Status.CONFIRMED
    prescription.confirmed_at = timezone.now()
    prescription.save(update_fields=['status', 'confirmed_at', 'updated_at'])
    log_action(AuditLog.Action.PRESCRIPTION_CONFIRM, request=request, user=prescription.user,
               prescription_id=prescription.pk, items=prescription.items.count())
    return []


def mark_edited(prescription, request=None, changed=None):
    """Any edit returns a prescription to draft until it is confirmed again."""
    if prescription.status == Prescription.Status.CONFIRMED:
        prescription.status = Prescription.Status.DRAFT
        prescription.confirmed_at = None
        prescription.save(update_fields=['status', 'confirmed_at', 'updated_at'])
    log_action(AuditLog.Action.PRESCRIPTION_UPDATE, request=request, user=prescription.user,
               prescription_id=prescription.pk, **({'fields': changed} if changed else {}))


@transaction.atomic
def delete_document(prescription, request=None):
    """Remove the uploaded document (and everything copied from it) but keep
    the prescription and the medicines the user has entered."""
    document = prescription.document
    if document is None:
        return False
    prescription.document = None
    prescription.recognised_text = ''
    prescription.save(update_fields=['document', 'recognised_text', 'updated_at'])
    prescription.items.update(source_text='')
    document.delete()  # post_delete signal removes the file
    log_action(AuditLog.Action.PRESCRIPTION_UPDATE, request=request, user=prescription.user,
               prescription_id=prescription.pk, document_deleted=True)
    return True


@transaction.atomic
def delete_prescription(prescription, request=None):
    document = prescription.document
    pk, user = prescription.pk, prescription.user
    prescription.delete()
    if document is not None:
        document.delete_file()
        document.delete()
    log_action(AuditLog.Action.PRESCRIPTION_DELETE, request=request, user=user, prescription_id=pk)
