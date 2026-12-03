from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from backend_2.forms import StilFormyMixin
from apps.reminders.models import WEEKDAYS, Schedule

from .models import Medication
from django.utils.translation import gettext, gettext_lazy

MAX_STOCK = Decimal('100000')
MAX_DOSE = Decimal('100')


class MedicationForm(StilFormyMixin, forms.ModelForm):
    start_date = forms.DateField(label=gettext_lazy('Start date'),
                                 widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    end_date = forms.DateField(label=gettext_lazy('End date (optional)'), required=False,
                               widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
                               help_text=gettext_lazy('Leave empty for an ongoing medicine.'))
    stock_quantity = forms.DecimalField(
        label=gettext_lazy('Current amount (optional)'), required=False, min_value=0, max_value=MAX_STOCK,
        decimal_places=2, help_text=gettext_lazy('How much you have now. Leave empty to not track stock.'))
    low_stock_threshold = forms.DecimalField(
        label=gettext_lazy('Warn me when only this much is left (optional)'), required=False, min_value=0,
        max_value=MAX_STOCK, decimal_places=2)

    class Meta:
        model = Medication
        fields = ('name', 'strength', 'form', 'unit', 'instructions', 'start_date', 'end_date',
                  'stock_quantity', 'low_stock_threshold', 'notes')
        labels = {'name': gettext_lazy('Medicine name'), 'strength': gettext_lazy('Strength (as prescribed)'),
                  'form': gettext_lazy('Form'), 'unit': gettext_lazy('Counted in'),
                  'instructions': gettext_lazy('Instructions (as written by your doctor)'), 'notes': gettext_lazy('Notes')}
        widgets = {'notes': forms.Textarea(attrs={'rows': 2}),
                   'name': forms.TextInput(attrs={'placeholder': gettext_lazy('Exactly as on the package or prescription')}),
                   'strength': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. 500 mg')})}

    def __init__(self, *args, from_prescription=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.from_prescription = from_prescription
        if self.instance.pk:
            # Stock is changed on the Inventory page so every change is logged.
            del self.fields['stock_quantity']
        if from_prescription:
            self.fields['confirm_details'] = forms.BooleanField(
                required=True,
                label=gettext('I checked the name, strength and instructions against my confirmed prescription.'))

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get('start_date'), cleaned.get('end_date')
        if start and end and end < start:
            self.add_error('end_date', gettext('The end date cannot be before the start date.'))
        if cleaned.get('low_stock_threshold') is not None and 'stock_quantity' in self.fields \
                and cleaned.get('stock_quantity') is None:
            self.add_error('low_stock_threshold', gettext('Enter the current amount to use a low-stock warning.'))
        return cleaned

    def service_data(self):
        data = {k: v for k, v in self.cleaned_data.items() if k != 'confirm_details'}
        return data


class ScheduleForm(StilFormyMixin, forms.ModelForm):
    time_of_day = forms.TimeField(label=gettext_lazy('Time'), widget=forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'))
    dose_amount = forms.DecimalField(label=gettext_lazy('Dose'), min_value=Decimal('0.01'), max_value=MAX_DOSE,
                                     decimal_places=2, widget=forms.NumberInput(attrs={'step': 'any'}))
    days = forms.MultipleChoiceField(label=gettext_lazy('Days'), choices=[(str(i), label) for i, label in WEEKDAYS],
                                     widget=forms.CheckboxSelectMultiple, initial=[str(i) for i, _ in WEEKDAYS])

    class Meta:
        model = Schedule
        fields = ('time_of_day', 'dose_amount', 'note')
        labels = {'note': gettext_lazy('Note (optional)')}
        help_texts = {'note': ''}
        widgets = {'note': forms.TextInput(attrs={'placeholder': gettext_lazy('e.g. after breakfast')})}

    def __init__(self, *args, medication=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.medication = medication
        if self.instance.pk:
            self.initial['days'] = [str(i) for i in self.instance.weekday_list]
        if medication is not None and medication.source == Medication.Source.PRESCRIPTION:
            self.fields['confirm_schedule'] = forms.BooleanField(
                required=True,
                label=gettext('This time and dose match what my doctor prescribed.'))

    def clean_days(self):
        days = self.cleaned_data['days']
        if not days:
            raise ValidationError(gettext('Choose at least one day.'))
        return days

    def clean(self):
        cleaned = super().clean()
        time = cleaned.get('time_of_day')
        if time and self.medication is not None:
            clash = self.medication.schedules.filter(time_of_day=time)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error('time_of_day', gettext('This medicine already has a dose at this time.'))
        return cleaned

    def save(self, commit=True):
        schedule = super().save(commit=False)
        schedule.weekdays = sum(1 << int(day) for day in self.cleaned_data['days'])
        if self.medication is not None:
            schedule.medication = self.medication
        if commit:
            schedule.save()
        return schedule


class StockForm(StilFormyMixin, forms.Form):
    ACTION_CHOICES = [('refill', gettext_lazy('Add a refill')), ('set', gettext_lazy('Set the exact amount'))]
    action = forms.ChoiceField(choices=ACTION_CHOICES, initial='refill')
    quantity = forms.DecimalField(min_value=0, max_value=MAX_STOCK, decimal_places=2,
                                  widget=forms.NumberInput(attrs={'step': 'any'}))
    note = forms.CharField(required=False, max_length=200)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('action') == 'refill' and cleaned.get('quantity') is not None \
                and cleaned['quantity'] <= 0:
            self.add_error('quantity', gettext('Enter an amount greater than zero.'))
        return cleaned
