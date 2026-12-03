from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.accounts.models import TIMEZONE_CHOICES
from apps.health.models import HealthProfile

from .models import FamilyAccess, FamilyMember
from .services import GRANTABLE_ROLES
from django.utils.translation import gettext, gettext_lazy


def _style(form):
    for field in form.fields.values():
        if isinstance(field.widget, (forms.CheckboxInput, forms.ClearableFileInput)):
            continue
        css = 'input input--select' if isinstance(field.widget, forms.Select) else 'input'
        field.widget.attrs.setdefault('class', css)


class MemberForm(forms.Form):
    full_name = forms.CharField(max_length=150, label=gettext_lazy('Full name'))
    date_of_birth = forms.DateField(label=gettext_lazy('Date of birth'), widget=forms.DateInput(attrs={'type': 'date'}))
    relationship = forms.ChoiceField(choices=[('', 'Choose…')] + list(FamilyMember.Relationship.choices),
                                     label=gettext_lazy('Relationship to you'))
    sex = forms.ChoiceField(choices=HealthProfile.Sex.choices, required=False, label=gettext_lazy('Gender (optional)'))
    blood_type = forms.ChoiceField(choices=HealthProfile.BloodType.choices, required=False,
                                   label=gettext_lazy('Blood group (optional)'))
    height_cm = forms.DecimalField(required=False, min_value=Decimal('30'), max_value=Decimal('260'),
                                   decimal_places=1, label=gettext_lazy('Height, cm (optional)'))
    weight_kg = forms.DecimalField(required=False, min_value=Decimal('1'), max_value=Decimal('500'),
                                   decimal_places=1, label=gettext_lazy('Weight, kg (optional)'))
    allergies = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={'rows': 2}),
                                label=gettext_lazy('Allergies (optional)'))
    chronic_conditions = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={'rows': 2}),
                                         label=gettext_lazy('Chronic conditions (optional)'))
    timezone = forms.ChoiceField(choices=TIMEZONE_CHOICES, label=gettext_lazy('Time zone for reminders'))
    photo = forms.ImageField(required=False, label=gettext_lazy('Profile photo (optional)'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['date_of_birth'].widget.attrs['max'] = timezone.localdate().isoformat()
        _style(self)

    def clean_date_of_birth(self):
        value = self.cleaned_data['date_of_birth']
        if value > timezone.localdate():
            raise forms.ValidationError(gettext('The date of birth cannot be in the future.'))
        if value.year < 1900:
            raise forms.ValidationError(gettext('Check the year of birth.'))
        return value


class NewMemberForm(MemberForm):
    authority_basis = forms.ChoiceField(
        choices=[('', 'Choose…'), (FamilyMember.Authority.PARENT_GUARDIAN, FamilyMember.Authority.PARENT_GUARDIAN.label),
                 (FamilyMember.Authority.LEGAL_REPRESENTATIVE, FamilyMember.Authority.LEGAL_REPRESENTATIVE.label),
                 (FamilyMember.Authority.ADULT_CONSENT, FamilyMember.Authority.ADULT_CONSENT.label)],
        label=gettext_lazy('On what basis do you manage this person\'s health information?'))
    authority_confirmed = forms.BooleanField(
        label=gettext_lazy('I confirm this is true. I understand MY HEALTH records this as my declaration and does not verify it.'))

    field_order = ['full_name', 'date_of_birth', 'relationship', 'authority_basis', 'authority_confirmed']


class LinkedMemberForm(forms.Form):
    relationship = forms.ChoiceField(choices=FamilyMember.Relationship.choices, label=gettext_lazy('Relationship to you'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


ROLE_CHOICES = [(r.value, r.label) for r in GRANTABLE_ROLES]


class ShareForm(forms.Form):
    email = forms.EmailField(label=gettext_lazy("Recipient's email (their MY HEALTH account)"))
    role = forms.ChoiceField(choices=ROLE_CHOICES, initial=FamilyAccess.Role.VIEWER, label=gettext_lazy('Role'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class RequestAccessForm(ShareForm):
    relationship = forms.ChoiceField(choices=[('', 'Choose…')] + list(FamilyMember.Relationship.choices),
                                     label=gettext_lazy('This person is your'))


class RoleForm(forms.Form):
    role = forms.ChoiceField(choices=ROLE_CHOICES)
