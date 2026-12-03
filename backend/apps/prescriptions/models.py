"""Prescriptions: the uploaded document, the prescription and its items.

A prescription produced by recognition is always a *draft* until the
owner has checked every line against the original and confirmed it.
"""

import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.core.signals import setting_changed
from django.dispatch import receiver
from django.utils.functional import LazyObject, empty
from django.utils.translation import gettext, gettext_lazy
from apps.core.i18n import ldate


class NoURLFileSystemStorage(FileSystemStorage):
    """Never produces a URL: files are served only by owner-checked views."""

    def url(self, name):
        raise ValueError(gettext('Private files have no public URL.'))


class PrivateStorage(LazyObject):
    """Files outside MEDIA_ROOT, with no public URL."""

    def _setup(self):
        self._wrapped = NoURLFileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT,
                                          file_permissions_mode=0o600,
                                          directory_permissions_mode=0o700)


private_storage = PrivateStorage()


@receiver(setting_changed)
def _reset_private_storage(sender, setting, **kwargs):
    if setting == 'PRIVATE_MEDIA_ROOT':
        private_storage._wrapped = empty


def get_private_storage():
    # A callable keeps the machine-specific path out of migrations.
    return private_storage


def document_upload_to(instance, filename):
    # The original file name is never used on disk.
    return f'prescriptions/{instance.user_id}/{uuid.uuid4().hex}.{instance.extension}'


class PrescriptionDocument(models.Model):
    class FileType(models.TextChoices):
        JPEG = 'image/jpeg', gettext_lazy('JPEG image')
        PNG = 'image/png', gettext_lazy('PNG image')
        WEBP = 'image/webp', gettext_lazy('WebP image')
        PDF = 'application/pdf', gettext_lazy('PDF document')

    EXTENSIONS = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp',
                  'application/pdf': 'pdf'}

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='prescription_documents')
    file = models.FileField(storage=get_private_storage, upload_to=document_upload_to)
    original_name = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=40, choices=FileType.choices)
    size = models.PositiveIntegerField()
    pages = models.PositiveSmallIntegerField(default=1)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Document #{self.pk} ({self.content_type})'

    @property
    def extension(self):
        return self.EXTENSIONS[self.content_type]

    @property
    def is_pdf(self):
        return self.content_type == self.FileType.PDF

    def delete_file(self):
        if self.file:
            self.file.storage.delete(self.file.name)


class Prescription(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', gettext_lazy('Needs your review')
        CONFIRMED = 'confirmed', gettext_lazy('Confirmed')

    class Source(models.TextChoices):
        MANUAL = 'manual', gettext_lazy('Entered manually')
        LOCAL_OCR = 'local_ocr', gettext_lazy('Local text recognition')
        AI = 'ai', gettext_lazy('AI recognition')
        DOCUMENT_ONLY = 'document_only', gettext_lazy('Document only')

    class Recognition(models.TextChoices):
        NOT_RUN = 'not_run', gettext_lazy('Not run')
        OK = 'ok', gettext_lazy('Text recognised')
        NOTHING_FOUND = 'nothing_found', gettext_lazy('No medicines found')
        NO_TEXT = 'no_text', gettext_lazy('No readable text')
        UNAVAILABLE = 'unavailable', gettext_lazy('Not connected')
        FAILED = 'failed', gettext_lazy('Failed')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='prescriptions')
    document = models.OneToOneField(PrescriptionDocument, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='prescription')
    title = models.CharField(max_length=120, blank=True)
    doctor_name = models.CharField(max_length=120, blank=True)
    clinic_name = models.CharField(max_length=160, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT,
                              db_index=True)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    recognition_status = models.CharField(max_length=16, choices=Recognition.choices,
                                          default=Recognition.NOT_RUN)
    recognition_provider = models.CharField(max_length=40, blank=True)
    recognition_message = models.CharField(max_length=500, blank=True)
    recognised_text = models.TextField(blank=True)
    ai_consent_at = models.DateTimeField(null=True, blank=True)

    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        if self.title:
            return self.title
        names = [i.medicine_name for i in self.items.all() if i.medicine_name][:2]
        if names:
            return ', '.join(names) + ('…' if self.items.count() > 2 else '')
        return (gettext('Prescription of {date}').format(date=ldate(self.created_at)) if self.created_at
                else gettext('Prescription'))

    @property
    def is_confirmed(self):
        return self.status == self.Status.CONFIRMED


class PrescriptionItem(models.Model):
    class Form(models.TextChoices):
        UNSPECIFIED = '', gettext_lazy('Not specified')
        TABLET = 'tablet', gettext_lazy('Tablet')
        CAPSULE = 'capsule', gettext_lazy('Capsule')
        SYRUP = 'syrup', gettext_lazy('Syrup')
        SUSPENSION = 'suspension', gettext_lazy('Suspension')
        SOLUTION = 'solution', gettext_lazy('Solution')
        INJECTION = 'injection', gettext_lazy('Injection')
        DROPS = 'drops', gettext_lazy('Drops')
        OINTMENT = 'ointment', gettext_lazy('Ointment')
        CREAM = 'cream', gettext_lazy('Cream')
        GEL = 'gel', gettext_lazy('Gel')
        SPRAY = 'spray', gettext_lazy('Spray')
        INHALER = 'inhaler', gettext_lazy('Inhaler')
        POWDER = 'powder', gettext_lazy('Powder')
        SUPPOSITORY = 'suppository', gettext_lazy('Suppository')
        PATCH = 'patch', gettext_lazy('Patch')
        OTHER = 'other', gettext_lazy('Other')

    prescription = models.ForeignKey(Prescription, on_delete=models.CASCADE, related_name='items')
    position = models.PositiveSmallIntegerField(default=0)
    medicine_name = models.CharField(max_length=160, blank=True)
    strength = models.CharField(max_length=60, blank=True,
                                help_text=gettext_lazy('As written, e.g. 500 mg or 5 mg/ml.'))
    form = models.CharField(max_length=16, choices=Form.choices, blank=True)
    instructions = models.CharField(max_length=300, blank=True,
                                    help_text=gettext_lazy("As written by the doctor, e.g. '1 tablet twice a day'."))
    quantity = models.CharField(max_length=60, blank=True)
    duration = models.CharField(max_length=60, blank=True)

    # Recognition trace — what the scanner actually read, for comparison
    source_text = models.CharField(max_length=500, blank=True)
    recognition_confidence = models.FloatField(null=True, blank=True)
    recognition_issues = models.JSONField(default=list, blank=True)
    was_recognised = models.BooleanField(default=False)
    verified = models.BooleanField(default=False)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return self.medicine_name or f'Item #{self.pk}'
