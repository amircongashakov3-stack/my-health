from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from apps.health.models import Measurement
from apps.health.services import latest_by_kind
from apps.medicines import services as medicine_services
from apps.medicines.models import Medication
from apps.prescriptions.models import Prescription
from apps.reminders import services as reminder_services
from apps.reports.models import LabReport

from .navigation import PLACEHOLDER_KEYS, SECTIONS, get_section

MODULES = [
    {
        'icon': 'scan',
        'title': gettext_lazy('AI Prescription Scanner'),
        'text': gettext_lazy('Upload a photo or PDF of a prescription. You review and '
                'confirm every recognised field before it is saved.'),
    },
    {
        'icon': 'pin',
        'title': gettext_lazy('Pharmacy Finder'),
        'text': gettext_lazy('Prices and availability in the city from your profile. '
                'Location is used only with your permission.'),
    },
    {
        'icon': 'bell',
        'title': gettext_lazy('Medicine Reminder'),
        'text': gettext_lazy('Schedules based on confirmed prescriptions, intake history '
                'and remaining stock.'),
    },
    {
        'icon': 'pulse',
        'title': gettext_lazy('Personal Health'),
        'text': gettext_lazy('Weight, blood pressure, pulse, sleep and activity with '
                'history and trend charts.'),
    },
    {
        'icon': 'family',
        'title': gettext_lazy('Family Health'),
        'text': gettext_lazy('Profiles for family members with consent-based access '
                'and shared reminders.'),
    },
    {
        'icon': 'flask',
        'title': gettext_lazy('AI Lab Analyzer'),
        'text': gettext_lazy('Extract values and reference ranges from lab reports and '
                'see plain-language explanations. No diagnoses.'),
    },
    {
        'icon': 'swap',
        'title': gettext_lazy('Medicine Alternatives'),
        'text': gettext_lazy('Compare products with the same active ingredient. Any '
                'substitution must be confirmed by a doctor or pharmacist.'),
    },
    {
        'icon': 'note',
        'title': gettext_lazy('Doctor Visit Preparation'),
        'text': gettext_lazy('Symptom diary, current medicines and your questions, '
                'collected into one report for the visit.'),
    },
    {
        'icon': 'box',
        'title': gettext_lazy('Expiration Control'),
        'text': gettext_lazy('Your home medicine cabinet with quantities and alerts '
                'before medicines expire.'),
    },
    {
        'icon': 'shield',
        'title': gettext_lazy('Emergency Card'),
        'text': gettext_lazy('Allergies, key conditions and contacts behind protected '
                'QR access — never in a public code.'),
    },
]

PRINCIPLES = [
    (gettext_lazy('Your data stays yours'),
     gettext_lazy('Each account sees only its own records and family profiles shared '
     'with explicit consent. Export or delete your data at any time.')),
    (gettext_lazy('You confirm, the system assists'),
     gettext_lazy('Recognised prescriptions and lab values are always shown for review. '
     'MY HEALTH never guesses a medicine name or dose.')),
    (gettext_lazy('No diagnoses, no dosing advice'),
     gettext_lazy('Explanations help you understand your results. Decisions about '
     'treatment stay with your doctor or pharmacist.')),
]


def landing(request):
    return render(request, 'core/landing.html', {
        'modules': MODULES,
        'principles': PRINCIPLES,
    })


@login_required
def dashboard(request):
    """Overview built only from real account data — no invented metrics."""
    from backend_2.son import servisy
    user = request.user
    upcoming = [{**s, 'url': reverse('core:section', args=[s['key']])}
                for s in SECTIONS if s['key'] in PLACEHOLDER_KEYS]
    latest = latest_by_kind(user)
    reminder_services.collect_notifications(user)
    meds_today = reminder_services.today_overview(user)
    return render(request, 'core/dashboard.html', {
        'meds_today': meds_today,
        'active_courses': Medication.objects.filter(user=user, status=Medication.Status.ACTIVE)
                                            .prefetch_related('schedules'),
        'low_stock': medicine_services.low_stock(user),
        'lab_latest': LabReport.objects.filter(user=user, status=LabReport.Status.CONFIRMED).prefetch_related('results').first(),
        'lab_drafts': LabReport.objects.filter(user=user, status=LabReport.Status.DRAFT).count(),
        'today': timezone.localdate(),
        'activity': user.audit_logs.all()[:6],
        'upcoming': upcoming,
        'health_tiles': [
            (kind, Measurement.Kind(kind).label, latest.get(kind))
            for kind in (Measurement.Kind.WEIGHT, Measurement.Kind.BLOOD_PRESSURE,
                         Measurement.Kind.PULSE)
        ],
        'health_recent': Measurement.objects.filter(user=user)[:5],
        'health_total': Measurement.objects.filter(user=user).count(),
        'rx_drafts': Prescription.objects.filter(user=user, status=Prescription.Status.DRAFT).count(),
        'rx_confirmed': Prescription.objects.filter(user=user, status=Prescription.Status.CONFIRMED).count(),
        'sleep': servisy.svodka(user),
    })


@login_required
def section_placeholder(request, section):
    if section not in PLACEHOLDER_KEYS:
        raise Http404(gettext('Unknown section'))
    return render(request, 'core/section_placeholder.html', {
        'section': get_section(section),
    })


def page_not_found(request, exception):
    return render(request, 'core/404.html', status=404)


# ---------------------------------------------------------------- language (Stage 14)

from django.conf import settings as _settings  # noqa: E402
from django.utils.http import url_has_allowed_host_and_scheme  # noqa: E402
from django.views.decorators.http import require_POST as _require_POST  # noqa: E402


@_require_POST
def set_language(request):
    """POST {language, next}. Validates the code (only supported languages) and
    the redirect target (same host only — no open redirect). Saves the choice
    on the signed-in ACCOUNT and in a cookie. Does not touch country, city,
    time zone or the open medical profile."""
    from django.http import HttpResponseBadRequest, HttpResponseRedirect
    from django.utils import translation

    from .i18n import normalize
    language = normalize(request.POST.get('language'))
    if language is None:
        return HttpResponseBadRequest('Unsupported language.')
    target = request.POST.get('next') or request.headers.get('referer') or '/'
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                           require_https=request.is_secure()):
        target = '/'
    account = getattr(request, 'account', None) or request.user
    if account.is_authenticated and not account.is_family_profile and account.language != language:
        from django.contrib.auth import get_user_model
        get_user_model().objects.filter(pk=account.pk).update(language=language)
    translation.activate(language)
    response = HttpResponseRedirect(target)
    response.set_cookie(_settings.LANGUAGE_COOKIE_NAME, language, max_age=_settings.LANGUAGE_COOKIE_AGE,
                        samesite=_settings.LANGUAGE_COOKIE_SAMESITE, httponly=_settings.LANGUAGE_COOKIE_HTTPONLY,
                        secure=_settings.LANGUAGE_COOKIE_SECURE)
    return response
