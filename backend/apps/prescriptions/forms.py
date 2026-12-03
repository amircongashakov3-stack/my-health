from django import forms
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory
from django.utils import timezone

from backend_2.forms import StilFormyMixin

from . import services
from .models import Prescription, PrescriptionItem
from .validators import check_upload
from django.utils.translation import gettext, gettext_lazy


class ScanForm(StilFormyMixin, forms.Form):
    METHOD_CHOICES = [
        (services.METHOD_LOCAL, gettext_lazy('Recognise text on this server')),
        (services.METHOD_AI, gettext_lazy('Recognise with AI (external service)')),
        (services.METHOD_NONE, gettext_lazy('Just save the document — I will type the medicines')),
    ]

    document = forms.FileField(
        label=gettext_lazy('Prescription photo or PDF'),
        widget=forms.ClearableFileInput(attrs={'accept': 'image/jpeg,image/png,image/webp,application/pdf'}),
    )
    method = forms.ChoiceField(choices=METHOD_CHOICES, widget=forms.RadioSelect,
                               initial=services.METHOD_LOCAL)
    ai_consent = forms.BooleanField(required=False)

    def __init__(self, *args, status=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.status = status or services.scanner_status()

    def clean_document(self):
        checked = check_upload(self.cleaned_data['document'])
        self.checked_upload = checked
        return self.cleaned_data['document']

    def clean(self):
        cleaned = super().clean()
        method = cleaned.get('method')
        checked = getattr(self, 'checked_upload', None)
        if method == services.METHOD_LOCAL and checked is not None:
            problem = services.local_method_problem(checked, self.status)
            if problem:
                self.add_error('method', problem)
        if method == services.METHOD_AI:
            if not self.status['ai']['available']:
                self.add_error('method', gettext('AI recognition is not connected on this server.'))
            elif not cleaned.get('ai_consent'):
                self.add_error('ai_consent', gettext('To use AI recognition, agree to send this document '
                                             'to the AI service — or choose another option.'))
        return cleaned


class PrescriptionForm(StilFormyMixin, forms.ModelForm):
    issued_on = forms.DateField(required=False, label=gettext_lazy('Date issued'),
                                widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    class Meta:
        model = Prescription
        fields = ('title', 'doctor_name', 'clinic_name', 'issued_on', 'notes')
        labels = {'title': gettext_lazy('Name for this prescription (optional)'), 'doctor_name': gettext_lazy('Doctor'),
                  'clinic_name': gettext_lazy('Clinic or hospital'), 'notes': gettext_lazy('Notes')}
        widgets = {'notes': forms.Textarea(attrs={'rows': 2})}

    def clean_issued_on(self):
        value = self.cleaned_data.get('issued_on')
        if value and value > timezone.localdate():
            raise ValidationError(gettext('The issue date cannot be in the future.'))
        return value


class PrescriptionItemForm(StilFormyMixin, forms.ModelForm):
    class Meta:
        model = PrescriptionItem
        fields = ('medicine_name', 'strength', 'form', 'instructions', 'quantity', 'duration',
                  'verified')
        labels = {'medicine_name': gettext_lazy('Medicine name'), 'strength': gettext_lazy('Strength / dose'),
                  'form': gettext_lazy('Form'), 'instructions': gettext_lazy('How to take (as written)'),
                  'quantity': gettext_lazy('Quantity'), 'duration': gettext_lazy('Duration'),
                  'verified': gettext_lazy('I checked this against the document')}
        widgets = {
            'medicine_name': forms.TextInput(attrs={'placeholder': gettext_lazy('Exactly as on the prescription')}),
            'strength': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. 500 mg')}),
            'instructions': forms.TextInput(attrs={'placeholder': gettext_lazy("e.g. 1 tablet twice a day")}),
            'quantity': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. 20 tablets')}),
            'duration': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. 7 days')}),
        }
        help_texts = {'strength': '', 'instructions': ''}

    def has_changed(self):
        # A blank new row that the user never touched is not a medicine.
        if not self.instance.pk:
            meaningful = ('medicine_name', 'strength', 'instructions', 'quantity', 'duration', 'form')
            return any(self.data.get(self.add_prefix(name)) for name in meaningful)
        return super().has_changed()


ItemFormSet = inlineformset_factory(
    Prescription, PrescriptionItem, form=PrescriptionItemForm,
    extra=0, can_delete=True, max_num=30, validate_max=True,
)
