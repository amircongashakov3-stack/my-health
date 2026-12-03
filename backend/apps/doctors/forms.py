from django import forms

from apps.accounts.models import TIMEZONE_CHOICES, City

from .models import LANGUAGES, Appointment, Clinic, Doctor, Message, Specialty
from django.utils.translation import gettext, gettext_lazy


def _style(form):
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple, forms.RadioSelect)):
            continue
        widget.attrs.setdefault('class', 'input input--select' if isinstance(widget, forms.Select) else 'input')


class DoctorSearchForm(forms.Form):
    SORTS = [('name', gettext_lazy('Name')), ('price', gettext_lazy('Price: low to high')), ('price_desc', gettext_lazy('Price: high to low')),
             ('rating', gettext_lazy('Rating'))]
    q = forms.CharField(required=False, max_length=80, label=gettext_lazy('Doctor or clinic name'))
    specialty = forms.ModelChoiceField(queryset=Specialty.objects.filter(is_active=True), required=False,
                                       empty_label=gettext_lazy('Any specialty'))
    city = forms.ModelChoiceField(queryset=City.objects.select_related('country'), required=False,
                                  empty_label=gettext_lazy('My city'))
    language = forms.ChoiceField(choices=[('', gettext_lazy('Any language'))] + LANGUAGES, required=False)
    max_price = forms.DecimalField(required=False, min_value=0, max_digits=10, decimal_places=2,
                                   label=gettext_lazy('Max price (your city\'s currency)'))
    verified = forms.BooleanField(required=False, label=gettext_lazy('Verified only'))
    sort = forms.ChoiceField(choices=SORTS, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class ClinicSearchForm(forms.Form):
    q = forms.CharField(required=False, max_length=80, label=gettext_lazy('Clinic or doctor name'))
    kind = forms.ChoiceField(choices=[('', gettext_lazy('Any type'))] + list(Clinic.Kind.choices), required=False)
    specialty = forms.ModelChoiceField(queryset=Specialty.objects.filter(is_active=True), required=False,
                                       empty_label=gettext_lazy('Any specialty'))
    city = forms.ModelChoiceField(queryset=City.objects.select_related('country'), required=False,
                                  empty_label=gettext_lazy('My city'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class AppointmentRequestForm(forms.Form):
    starts_at = forms.DateTimeField(widget=forms.HiddenInput)
    clinic = forms.ModelChoiceField(queryset=Clinic.objects.none(), required=False, empty_label=gettext_lazy('Any of the doctor\'s clinics'))
    kind = forms.ChoiceField(choices=Appointment.Kind.choices, label=gettext_lazy('Type'))
    reason = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={'rows': 3}),
                             label=gettext_lazy('Reason for the visit (optional)'),
                             help_text=gettext_lazy('Shared with the doctor. Do not write anything you do not want them to read.'))

    def __init__(self, *args, doctor=None, **kwargs):
        super().__init__(*args, **kwargs)
        if doctor is not None:
            self.fields['clinic'].queryset = doctor.clinics.filter(is_active=True)
        _style(self)


class ReviewForm(forms.Form):
    rating = forms.TypedChoiceField(choices=[(i, f'{i} ★') for i in range(5, 0, -1)], coerce=int,
                                    widget=forms.RadioSelect)
    comment = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={'rows': 3}),
                              label=gettext_lazy('Comment (optional, shown publicly without your name)'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class MessageForm(forms.Form):
    body = forms.CharField(max_length=Message.MAX_LENGTH, widget=forms.Textarea(attrs={'rows': 3}), label=gettext_lazy('Message'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class ApplicationForm(forms.Form):
    full_name = forms.CharField(max_length=150, label=gettext_lazy('Full name as in your licence'))
    specialty = forms.ModelChoiceField(queryset=Specialty.objects.filter(is_active=True), required=False)
    licence_reference = forms.CharField(max_length=120, label=gettext_lazy('Licence or registry number'),
                                        help_text=gettext_lazy('Staff use it to check your licence. Do not upload documents here.'))
    message = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class ProviderProfileForm(forms.ModelForm):
    languages = forms.MultipleChoiceField(choices=LANGUAGES, required=False, widget=forms.CheckboxSelectMultiple)
    timezone = forms.ChoiceField(choices=TIMEZONE_CHOICES)

    class Meta:
        model = Doctor
        fields = ('description', 'qualifications', 'experience_years', 'languages', 'consultation_price', 'currency',
                  'accepts_appointments', 'accepts_messages', 'appointment_minutes', 'timezone')
        widgets = {'description': forms.Textarea(attrs={'rows': 3}), 'qualifications': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class HoursForm(forms.Form):
    weekday = forms.TypedChoiceField(choices=[(i, d) for i, d in enumerate(
        [gettext_lazy('Monday'), gettext_lazy('Tuesday'), gettext_lazy('Wednesday'), gettext_lazy('Thursday'), gettext_lazy('Friday'), gettext_lazy('Saturday'), gettext_lazy('Sunday')])], coerce=int)
    start_time = forms.TimeField(widget=forms.TimeInput(attrs={'type': 'time'}))
    end_time = forms.TimeField(widget=forms.TimeInput(attrs={'type': 'time'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('start_time') and cleaned.get('end_time') and cleaned['end_time'] <= cleaned['start_time']:
            raise forms.ValidationError(gettext('The end must be after the start.'))
        return cleaned


class TimeOffForm(forms.Form):
    start_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    end_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    note = forms.CharField(required=False, max_length=120)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('start_date') and cleaned.get('end_date') and cleaned['end_date'] < cleaned['start_date']:
            raise forms.ValidationError(gettext('The end date must not be before the start date.'))
        return cleaned
