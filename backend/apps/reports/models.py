"""Lab reports: the uploaded document, the report, its results and the
user's own analyte list for trends.

Safety model:
* A result's flag (above / below / within) is computed ONLY from the
  laboratory's own reference range printed on that row. There are no
  built-in normal values in MY HEALTH.
* Numbers are always re-derived from the text the user confirmed
  (value_text / range_text), so what is shown can be traced to the document.
* Only results of CONFIRMED reports appear in trends and comparisons.
"""

import re
import uuid

from django.conf import settings
from django.db import models

from apps.prescriptions.models import Prescription, PrescriptionDocument, get_private_storage

from .parser import compare, parse_range, parse_value
from django.utils.translation import gettext_lazy
from apps.core.i18n import ldate


def lab_upload_to(instance, filename):
    # The original file name is never used on disk.
    return f'lab_reports/{instance.user_id}/{uuid.uuid4().hex}.{instance.extension}'


def name_key(text):
    """Automatic grouping key: the SAME name, ignoring only letter case and
    spacing. Symbols are kept, so "Neutrophils %" and "Neutrophils #" stay
    apart; anything else needs an explicit merge by the user."""
    return re.sub(r'\s+', ' ', (text or '').casefold()).strip()[:160]


def unit_key(text):
    return re.sub(r'\s+', '', (text or '').casefold())


class LabDocument(models.Model):
    FileType = PrescriptionDocument.FileType
    EXTENSIONS = PrescriptionDocument.EXTENSIONS

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_documents')
    file = models.FileField(storage=get_private_storage, upload_to=lab_upload_to)
    original_name = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=40, choices=FileType.choices)
    size = models.PositiveIntegerField()
    pages = models.PositiveSmallIntegerField(default=1)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Lab document #{self.pk}'

    @property
    def extension(self):
        return self.EXTENSIONS[self.content_type]

    @property
    def is_pdf(self):
        return self.content_type == self.FileType.PDF

    def delete_file(self):
        if self.file:
            self.file.storage.delete(self.file.name)


class LabReport(models.Model):
    Status = Prescription.Status

    class Recognition(models.TextChoices):
        # Same stored values as prescriptions; wording for lab reports.
        NOT_RUN = 'not_run', gettext_lazy('Not run')
        OK = 'ok', gettext_lazy('Text recognised')
        NOTHING_FOUND = 'nothing_found', gettext_lazy('No results found')
        NO_TEXT = 'no_text', gettext_lazy('No readable text')
        UNAVAILABLE = 'unavailable', gettext_lazy('Not connected')
        FAILED = 'failed', gettext_lazy('Failed')

    class NumberFormat(models.TextChoices):
        UNSET = '', gettext_lazy('Not chosen — numbers like 1,234 or 1.234 stay unread')
        DOT = 'dot', gettext_lazy('Decimal point: 1,234.5 means one thousand two hundred thirty-four and a half')
        COMMA = 'comma', gettext_lazy('Decimal comma: 1.234,5 means one thousand two hundred thirty-four and a half')

    class Source(models.TextChoices):
        MANUAL = 'manual', gettext_lazy('Entered manually')
        LOCAL_OCR = 'local_ocr', gettext_lazy('Local text recognition')
        AI = 'ai', gettext_lazy('AI recognition')
        DOCUMENT_ONLY = 'document_only', gettext_lazy('Document only')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_reports')
    document = models.OneToOneField(LabDocument, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='report')
    title = models.CharField(max_length=120, blank=True)
    lab_name = models.CharField(max_length=160, blank=True)
    collected_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    number_format = models.CharField(
        max_length=5, choices=NumberFormat.choices, default=NumberFormat.UNSET, blank=True,
        help_text=gettext_lazy('Chosen by the user. Until then, numbers that can be read two ways get no value.'))

    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    recognition_status = models.CharField(max_length=16, choices=Recognition.choices,
                                          default=Recognition.NOT_RUN)
    recognition_provider = models.CharField(max_length=40, blank=True)
    recognition_message = models.CharField(max_length=500, blank=True)
    recognised_text = models.TextField(blank=True)
    skipped_lines = models.JSONField(default=list, blank=True,
                                     help_text=gettext_lazy('Read lines with numbers that were not turned into rows.'))
    unread_pages = models.JSONField(default=list, blank=True,
                                    help_text=gettext_lazy('PDF pages that could not be read on this server.'))
    ai_consent_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-collected_on', '-created_at', '-id']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._loaded_format = self.number_format

    def __str__(self):
        return self.display_title

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.number_format != self._loaded_format:
            # Numbers are re-read from the text with the newly chosen format.
            self._loaded_format = self.number_format
            for result in self.results.all():
                result.report = self
                result.save()

    @property
    def display_title(self):
        if self.title:
            return self.title
        parts = [self.lab_name or 'Lab report']
        if self.collected_on:
            parts.append(ldate(self.collected_on))
        return ' · '.join(parts)

    @property
    def is_confirmed(self):
        return self.status == self.Status.CONFIRMED

    @property
    def out_of_range_count(self):
        return sum(1 for r in self.results.all() if r.flag in ('above', 'below'))

    @property
    def date(self):
        return self.collected_on or (self.created_at.date() if self.created_at else None)


class LabAnalyte(models.Model):
    """The user's own grouping of results for trends: one name + one unit.

    Created automatically only for an exact same name and unit; different
    names (e.g. "HGB" and "Hemoglobin") are linked only when the user merges
    them, and different units are never merged or converted."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_analytes')
    name = models.CharField(max_length=160)
    unit = models.CharField(max_length=40, blank=True)
    name_key = models.CharField(max_length=160)
    unit_key = models.CharField(max_length=40, blank=True)
    # Set when the user explicitly created or approved this test. Only then is
    # it reused automatically for later results with the same name and unit.
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name', 'unit']
        constraints = [models.UniqueConstraint(fields=['user', 'name_key', 'unit_key'],
                                               name='one_analyte_per_name_unit')]

    def __str__(self):
        return f'{self.name} ({self.unit})' if self.unit else self.name


class LabResult(models.Model):
    class Flag(models.TextChoices):
        BELOW = 'below', gettext_lazy("Below the lab's range")
        WITHIN = 'within', gettext_lazy("Within the lab's range")
        ABOVE = 'above', gettext_lazy("Above the lab's range")
        UNKNOWN = 'unknown', gettext_lazy('Range unknown / not comparable')
        NOT_NUMERIC = 'not_numeric', gettext_lazy('Not a number')

    report = models.ForeignKey(LabReport, on_delete=models.CASCADE, related_name='results')
    position = models.PositiveSmallIntegerField(default=0)
    analyte = models.ForeignKey(LabAnalyte, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='results')
    # As printed / as confirmed by the user
    name = models.CharField(max_length=160, blank=True)
    value_text = models.CharField(max_length=60, blank=True)
    unit = models.CharField(max_length=40, blank=True)
    range_text = models.CharField(max_length=80, blank=True,
                                  help_text=gettext_lazy("The laboratory's own reference range, as printed."))
    # Derived from the text above on every save
    value_number = models.DecimalField(max_digits=16, decimal_places=6, null=True, blank=True)
    value_qualifier = models.CharField(max_length=2, blank=True)
    range_low = models.DecimalField(max_digits=16, decimal_places=6, null=True, blank=True)
    range_high = models.DecimalField(max_digits=16, decimal_places=6, null=True, blank=True)
    range_low_inclusive = models.BooleanField(default=True)
    range_high_inclusive = models.BooleanField(default=True)
    flag = models.CharField(max_length=12, choices=Flag.choices, default=Flag.UNKNOWN)
    # As read from the document (OCR / AI after local checks) — never changed
    # afterwards; the fields above hold the user's (possibly corrected) text.
    name_original = models.CharField(max_length=160, blank=True)
    value_original = models.CharField(max_length=60, blank=True)
    unit_original = models.CharField(max_length=40, blank=True)
    range_original = models.CharField(max_length=80, blank=True)
    # AI-read fields that local recognition could not confirm; the user must
    # tick ai_fields_checked after comparing them with the document.
    ai_unverified_fields = models.JSONField(default=list, blank=True)
    ai_fields_checked = models.BooleanField(default=False)
    # Recognition trace
    source_text = models.CharField(max_length=500, blank=True)
    recognition_confidence = models.FloatField(null=True, blank=True)
    recognition_issues = models.JSONField(default=list, blank=True)
    was_recognised = models.BooleanField(default=False)
    verified = models.BooleanField(default=False)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return f'{self.name}: {self.value_text} {self.unit}'.strip()

    @property
    def number_format(self):
        return self.report.number_format if self.report_id else ''

    def recompute(self):
        value = parse_value(self.value_text, self.number_format)
        rng = parse_range(self.range_text, self.number_format)
        self.value_number = value.number
        self.value_qualifier = value.qualifier
        self.range_low, self.range_high = rng.low, rng.high
        self.range_low_inclusive, self.range_high_inclusive = rng.low_inclusive, rng.high_inclusive
        self.flag = compare(value, rng)

    def save(self, *args, **kwargs):
        self.recompute()
        super().save(*args, **kwargs)

    @property
    def number_warnings(self):
        """Shown for every row (typed or recognised); confirmation is blocked
        until the number can be read only one way."""
        from .parser import AMBIGUOUS_RANGE, AMBIGUOUS_VALUE
        out = []
        if self.value_text and parse_value(self.value_text, self.number_format).ambiguous:
            out.append(AMBIGUOUS_VALUE)
        if self.range_text and parse_range(self.range_text, self.number_format).ambiguous:
            out.append(AMBIGUOUS_RANGE)
        return out

    CORRECTABLE = (('name', 'name_original', 'Test'), ('value_text', 'value_original', 'Result'),
                   ('unit', 'unit_original', 'Unit'), ('range_text', 'range_original', "Lab's range"))

    @property
    def corrections(self):
        """[(label, as read, now)] where the user's text differs from what was read."""
        if not self.was_recognised or not any(getattr(self, orig) for _, orig, _ in self.CORRECTABLE):
            return []
        return [(label, getattr(self, orig), getattr(self, field)) for field, orig, label in self.CORRECTABLE
                if getattr(self, orig) != getattr(self, field)]

    @property
    def is_out_of_range(self):
        return self.flag in (self.Flag.ABOVE, self.Flag.BELOW)


class LabExplanation(models.Model):
    """A plain-language explanation produced with AI after explicit consent.

    Only items that passed every safety check are stored for display."""

    class Status(models.TextChoices):
        SHOWN = 'shown', gettext_lazy('Shown')
        PARTIAL = 'partial', gettext_lazy('Partly shown')
        REJECTED = 'rejected', gettext_lazy('Not shown (failed safety checks)')
        FAILED = 'failed', gettext_lazy('Failed')

    report = models.ForeignKey(LabReport, on_delete=models.CASCADE, related_name='explanations')
    # Hash of the confirmed results it was made for; shown only while they are unchanged.
    fingerprint = models.CharField(max_length=64, blank=True)
    catalog_version = models.CharField(max_length=20, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_explanations')
    status = models.CharField(max_length=10, choices=Status.choices)
    model = models.CharField(max_length=60, blank=True)
    consent_at = models.DateTimeField()
    items = models.JSONField(default=list, blank=True)
    rejected_count = models.PositiveSmallIntegerField(default=0)
    message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']


class LabReportVersion(models.Model):
    """History of a report: a full snapshot at every confirmation, and a
    record of what changed when a confirmed report is edited. The values live
    here (with the user's other medical data), never in the audit log."""

    class Kind(models.TextChoices):
        CONFIRMED = 'confirmed', gettext_lazy('Confirmed')
        EDITED = 'edited', gettext_lazy('Edited after confirmation')

    report = models.ForeignKey(LabReport, on_delete=models.CASCADE, related_name='versions')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_report_versions')
    number = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=Kind.choices)
    snapshot = models.JSONField(default=dict, blank=True)
    changes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-number', '-id']


class LabAnalyteMerge(models.Model):
    """The user's explicit decision that another name is the same test (same
    unit). Remembered for future reports and reversible."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_analyte_merges')
    target = models.ForeignKey(LabAnalyte, on_delete=models.CASCADE, related_name='merged_names')
    source_name = models.CharField(max_length=160)
    source_unit = models.CharField(max_length=40, blank=True)
    source_name_key = models.CharField(max_length=160)
    source_unit_key = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']

    @property
    def is_active(self):
        return self.undone_at is None


class LabCatalogMatch(models.Model):
    """The user's decision on an AI-suggested reviewed description for a test
    name + unit. A description from an AI suggestion is shown only after the
    user accepted it; a rejection stops it being suggested again."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='lab_catalog_matches')
    name = models.CharField(max_length=160)
    name_key = models.CharField(max_length=160)
    unit_key = models.CharField(max_length=40, blank=True)
    catalog_id = models.CharField(max_length=40)
    accepted = models.BooleanField()
    decided_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'name_key', 'unit_key', 'catalog_id'],
                                               name='one_decision_per_catalog_match')]
