from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from backend_2.forms import StilFormyMixin

from .models import HealthProfile, Measurement
from .validators import validate_measurement
from django.utils.translation import gettext, gettext_lazy

DATETIME_LOCAL = '%Y-%m-%dT%H:%M'


class HealthProfileForm(StilFormyMixin, forms.ModelForm):
    class Meta:
        model = HealthProfile
        fields = ('sex', 'blood_type', 'blood_type_confirmed', 'allergies',
                  'chronic_conditions', 'notes')
        labels = {
            'sex': gettext_lazy('Sex'),
            'blood_type': gettext_lazy('Blood type'),
            'blood_type_confirmed': gettext_lazy('Confirmed by a lab or medical document'),
            'allergies': gettext_lazy('Allergies'),
            'chronic_conditions': gettext_lazy('Long-term conditions'),
            'notes': gettext_lazy('Other notes'),
        }
        help_texts = {
            'allergies': gettext_lazy('For example, medicines or foods, as stated by your doctor.'),
            'chronic_conditions': gettext_lazy('Conditions already diagnosed by a doctor.'),
            'blood_type_confirmed': gettext_lazy('Only a confirmed blood type will be shown on your Emergency Card.'),
        }
        widgets = {
            'allergies': forms.Textarea(attrs={'rows': 3}),
            'chronic_conditions': forms.Textarea(attrs={'rows': 3}),
            'notes': forms.Textarea(attrs={'rows': 3}),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('blood_type_confirmed') and not cleaned.get('blood_type'):
            self.add_error('blood_type_confirmed', gettext('Choose a blood type before marking it confirmed.'))
        return cleaned


class MeasurementForm(StilFormyMixin, forms.ModelForm):
    measured_at = forms.DateTimeField(
        label=gettext_lazy('Date and time'),
        input_formats=[DATETIME_LOCAL, '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M:%S'],
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format=DATETIME_LOCAL),
    )

    class Meta:
        model = Measurement
        fields = ('kind', 'value', 'value2', 'activity_type', 'measured_at', 'comment')
        labels = {
            'kind': gettext_lazy('Measurement'),
            'value': gettext_lazy('Value'),
            'value2': gettext_lazy('Diastolic'),
            'activity_type': gettext_lazy('Type of activity'),
            'comment': gettext_lazy('Comment (optional)'),
        }
        widgets = {
            'value': forms.NumberInput(attrs={'step': 'any', 'inputmode': 'decimal'}),
            'value2': forms.NumberInput(attrs={'step': '1', 'inputmode': 'numeric'}),
            'activity_type': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. walking, cycling')}),
            'comment': forms.Textarea(attrs={'rows': 2, 'maxlength': 500}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['kind'].choices = Measurement.Kind.choices
        if self.instance.pk:
            # The type of an existing record cannot change; add a new one instead.
            self.fields['kind'].disabled = True
            self.initial['measured_at'] = timezone.localtime(self.instance.measured_at)
        elif not self.is_bound and 'measured_at' not in self.initial:
            self.initial['measured_at'] = timezone.localtime().replace(second=0, microsecond=0)

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get('kind')
        if not kind or any(f in self.errors for f in ('value', 'value2', 'measured_at')):
            return cleaned
        try:
            validate_measurement(kind, cleaned.get('value'), cleaned.get('value2'),
                                 cleaned.get('measured_at'))
        except ValidationError as error:
            for field, messages in error.message_dict.items():
                self.add_error(field, messages)
        return cleaned

    def service_data(self):
        data = {k: self.cleaned_data.get(k) for k in
                ('value', 'value2', 'activity_type', 'measured_at', 'comment')}
        data['activity_type'] = data['activity_type'] or ''
        data['comment'] = data['comment'] or ''
        return data


class MeasurementFilterForm(forms.Form):
    kind = forms.ChoiceField(required=False,
                             choices=[('', gettext_lazy('All measurements'))] + list(Measurement.Kind.choices))
    period = forms.ChoiceField(required=False, choices=[
        ('all', gettext_lazy('All time')), ('7', gettext_lazy('Last 7 days')), ('30', gettext_lazy('Last 30 days')), ('90', gettext_lazy('Last 90 days'))])
