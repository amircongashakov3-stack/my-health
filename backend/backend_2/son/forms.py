from decimal import Decimal

from django import forms
from django.utils.translation import gettext, gettext_lazy

from backend_2.forms import StilFormyMixin

from . import rekomendacii as rek
from . import servisy
from .models import PlanSna, ZapisSna

DATETIME_LOCAL = '%Y-%m-%dT%H:%M'


class FormaZapisiSna(StilFormyMixin, forms.ModelForm):
    sleep_start = forms.DateTimeField(label=gettext_lazy('Fell asleep'), input_formats=[DATETIME_LOCAL],
                                      widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format=DATETIME_LOCAL))
    woke_at = forms.DateTimeField(label=gettext_lazy('Woke up'), input_formats=[DATETIME_LOCAL],
                                  widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}, format=DATETIME_LOCAL))

    class Meta:
        model = ZapisSna
        fields = ('sleep_type', 'sleep_start', 'woke_at', 'awake_minutes', 'quality', 'awakenings', 'notes')
        labels = {'sleep_type': gettext_lazy('Type'), 'awake_minutes': gettext_lazy('Time awake during the period, minutes'),
                  'quality': gettext_lazy('How well did you sleep?'), 'awakenings': gettext_lazy('Number of awakenings'),
                  'notes': gettext_lazy('Notes (private)')}
        help_texts = {'awake_minutes': gettext_lazy('Subtracted from the period. Leave 0 if you do not know.'),
                      'sleep_start': gettext_lazy('When you actually fell asleep (an estimate is fine).')}
        widgets = {'notes': forms.Textarea(attrs={'rows': 2, 'maxlength': 1000}),
                   'awake_minutes': forms.NumberInput(attrs={'min': 0, 'max': 1439}),
                   'awakenings': forms.NumberInput(attrs={'min': 0, 'max': 50})}

    def __init__(self, *args, profile=None, **kwargs):
        self.profile = profile
        super().__init__(*args, **kwargs)
        self.fields['quality'].choices = [('', gettext('Not rated'))] + list(ZapisSna.Kachestvo.choices)
        self.fields['awake_minutes'].required = False

    def clean_awake_minutes(self):
        return self.cleaned_data.get('awake_minutes') or 0

    def clean(self):
        cleaned = super().clean()
        errors = servisy.proverit_zapis(self.profile, cleaned.get('sleep_start'), cleaned.get('woke_at'),
                                          cleaned.get('awake_minutes') or 0, exclude_pk=self.instance.pk)
        for field, message in errors.items():
            self.add_error(field, message)
        return cleaned


def _podpis_minut(m):
    return servisy.podpis_dlitelnosti(m)


class FormaPlanaSna(StilFormyMixin, forms.ModelForm):
    target = forms.TypedChoiceField(label=gettext_lazy('My planning target'), coerce=int, required=False, empty_value=None)
    usual_hours = forms.DecimalField(label=gettext_lazy('How long do you usually sleep? (hours)'), required=False,
                                     min_value=Decimal('1'), max_value=Decimal('20'), decimal_places=2,
                                     widget=forms.NumberInput(attrs={'step': '0.25'}))
    wake_time = forms.TimeField(label=gettext_lazy('Preferred wake-up time'), required=False,
                                widget=forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'))

    class Meta:
        model = PlanSna
        fields = ('wake_time', 'fall_asleep_minutes', 'activity_level', 'work_schedule',
                  'remind_prepare', 'prepare_lead_minutes', 'remind_bedtime', 'remind_wake', 'remind_record',
                  'remind_weekly')
        labels = {'fall_asleep_minutes': gettext_lazy('Time you usually need to fall asleep, minutes'),
                  'activity_level': gettext_lazy('Physical activity level'), 'work_schedule': gettext_lazy('Work schedule'),
                  'remind_prepare': gettext_lazy('Remind me to prepare for bed'),
                  'prepare_lead_minutes': gettext_lazy('Minutes before bedtime'),
                  'remind_bedtime': gettext_lazy('Planned bedtime'), 'remind_wake': gettext_lazy('Wake-up time'),
                  'remind_record': gettext_lazy('Remind me to record my sleep (15 minutes after waking)'),
                  'remind_weekly': gettext_lazy('Weekly sleep summary (Sundays)')}
        help_texts = {'activity_level': gettext_lazy('Optional. Used only for general tips, never to change sleep numbers.'),
                      'work_schedule': gettext_lazy('Optional. Used for shift-work tips and daytime-sleep schedules.')}
        widgets = {'fall_asleep_minutes': forms.NumberInput(attrs={'min': 0, 'max': 120}),
                   'prepare_lead_minutes': forms.NumberInput(attrs={'min': 5, 'max': 120})}

    def __init__(self, *args, rec=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.rec = rec
        choices = rek.varianty_celi(rec)
        self.fields['target'].choices = [('', gettext('Middle of the range (default)'))] + [
            (m, _podpis_minut(m)) for m in choices]
        if self.instance.target_minutes in choices:
            self.initial['target'] = self.instance.target_minutes
        if self.instance.usual_minutes:
            self.initial['usual_hours'] = Decimal(self.instance.usual_minutes) / 60
        self.fields['activity_level'].choices = PlanSna.Aktivnost.choices
        self.fields['work_schedule'].choices = PlanSna.GrafikRaboty.choices

    def clean(self):
        cleaned = super().clean()
        if any(cleaned.get(k) for k in ('remind_prepare', 'remind_bedtime', 'remind_wake', 'remind_record')) \
                and not cleaned.get('wake_time'):
            self.add_error('wake_time', gettext('Set a wake-up time to use bedtime and wake-up reminders.'))
        return cleaned

    def save(self, commit=True):
        plan = super().save(commit=False)
        plan.target_minutes = self.cleaned_data.get('target')
        usual = self.cleaned_data.get('usual_hours')
        plan.usual_minutes = int(usual * 60) if usual else None
        return plan
