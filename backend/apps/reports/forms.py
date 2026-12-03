from django import forms
from django.core.exceptions import ValidationError
from django.forms import inlineformset_factory
from django.utils import timezone

from backend_2.forms import StilFormyMixin
from apps.prescriptions.validators import check_upload

from . import services
from .models import LabReport, LabResult
from django.utils.translation import gettext, gettext_lazy


class LabScanForm(StilFormyMixin, forms.Form):
    document = forms.FileField(label=gettext_lazy('Lab report photo or PDF'))
    method = forms.ChoiceField(choices=[(services.METHOD_LOCAL, 'local'), (services.METHOD_AI, 'ai'),
                                        (services.METHOD_NONE, 'none')],
                               widget=forms.RadioSelect, initial=services.METHOD_LOCAL)
    ai_consent = forms.BooleanField(required=False)

    def __init__(self, *args, status=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.status = status or services.scanner_status()

    def clean_document(self):
        self.checked_upload = check_upload(self.cleaned_data['document'])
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
                self.add_error('ai_consent', gettext('To use AI recognition, agree to send this document to '
                                             'the AI service — or choose another option.'))
        return cleaned


class LabReportForm(StilFormyMixin, forms.ModelForm):
    collected_on = forms.DateField(required=False, label=gettext_lazy('Sample collected on'),
                                   widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    class Meta:
        model = LabReport
        fields = ('lab_name', 'collected_on', 'number_format', 'title', 'notes')
        labels = {'lab_name': gettext_lazy('Laboratory'), 'title': gettext_lazy('Name for this report (optional)'), 'notes': gettext_lazy('Notes'),
                  'number_format': gettext_lazy('How this report writes numbers')}
        widgets = {'notes': forms.Textarea(attrs={'rows': 2})}
        help_texts = {'number_format': gettext_lazy('Choose this only after looking at the document. Until it is chosen, '
                                       'numbers like 1,234 or 1.234 are not read as values.')}

    def clean_collected_on(self):
        value = self.cleaned_data.get('collected_on')
        if value and value > timezone.localdate():
            raise ValidationError(gettext('The collection date cannot be in the future.'))
        return value


class LabResultForm(StilFormyMixin, forms.ModelForm):
    class Meta:
        model = LabResult
        fields = ('name', 'value_text', 'unit', 'range_text', 'ai_fields_checked', 'verified')
        labels = {'name': gettext_lazy('Test'), 'value_text': gettext_lazy('Result'), 'unit': gettext_lazy('Unit'),
                  'range_text': gettext_lazy("Lab's reference range"), 'verified': gettext_lazy('I checked this against the document'),
                  'ai_fields_checked': gettext_lazy('I compared the AI-only fields with the document')}
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': gettext_lazy('As printed')}),
            'value_text': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. 5.4 or <0.1')}),
            'unit': forms.TextInput(attrs={'placeholder': gettext_lazy('As printed, e.g. mmol/L')}),
            'range_text': forms.TextInput(attrs={'placeholder': gettext_lazy('As printed, e.g. 3.9 - 5.9')}),
        }
        help_texts = {'range_text': ''}

    def has_changed(self):
        if not self.instance.pk:
            meaningful = ('name', 'value_text', 'unit', 'range_text')
            return any(self.data.get(self.add_prefix(n)) for n in meaningful)
        return super().has_changed()


ResultFormSet = inlineformset_factory(LabReport, LabResult, form=LabResultForm, extra=0,
                                      can_delete=True, max_num=200, validate_max=True)
