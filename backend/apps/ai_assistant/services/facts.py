"""Answers MY HEALTH computes itself — never by the AI.

Medication schedules, intake status, blood pressure arithmetic and the list
of directory specialties come from the existing application services, so
they are exact and available even when AI is off. They are shown as
"MY HEALTH (not AI)" cards. Only the OPEN medical profile is read, and
nothing here is sent anywhere.
"""

import datetime
import re
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from apps.core.i18n import ldate

# Internal pages the assistant may link to (key → url name, label). The AI may
# only return these keys; URLs are always built here.
MODULES = {
    'my_health': ('health:overview', gettext_lazy('My Health — measurements')),
    'blood_pressure': ('health:overview', gettext_lazy('My Health — blood pressure')),
    'prescriptions': ('prescriptions:list', gettext_lazy('Prescriptions')),
    'medicines': ('medicines:list', gettext_lazy('Medicines')),
    'reminders': ('reminders:today', gettext_lazy('Reminders — today')),
    'intake_history': ('reminders:history', gettext_lazy('Reminders — intake history')),
    'lab_reports': ('reports:list', gettext_lazy('Lab Reports')),
    'medicine_alternatives': ('alternatives:dashboard', gettext_lazy('Medicine Alternatives')),
    'pharmacies': ('pharmacies:index', gettext_lazy('Pharmacy Finder')),
    'doctors': ('doctors:list', gettext_lazy('Doctors & Clinics')),
    'specialties': ('doctors:specialties', gettext_lazy('Medical specialties')),
    'appointments': ('appointments:list', gettext_lazy('Appointments')),
    'family': ('family:dashboard', gettext_lazy('Family Health')),
}


def module_link(key):
    url_name, label = MODULES[key]
    return {'key': key, 'label': str(label), 'url': reverse(url_name)}


# ------------------------------------------------------------------ intents (keyword based)

INTENTS = {
    'next_dose': r'next (scheduled )?dose|next (pill|tablet|medicine)|when (should|do) i take|следующ\w* (доз|при[её]м|таблет)|когда (мне )?(принимать|пить)|вояи навбатӣ|дозаи навбатӣ|қабули навбатӣ|кай (бояд )?(нӯшам|қабул кунам|хӯрам)',
    'today_doses': r'(today|this morning|tonight).{0,40}(dose|took|taken|record|pill|medicine)|(dose|took|taken|record|pill).{0,40}today|сегодня|имрӯз',
    'schedule': r'(my|current|which|what) (medicines|medications|meds|pills|schedule)|medication schedule|in my schedule|расписани|мои лекарства|какие лекарства|ҷадвали (дору|қабул)|доруҳои ман|кадом доруҳо',
    'missed': r'miss(ed)?|forg(o|e)t|not recorded|пропу(щ|ст)|забыл|фаромӯш|қабул накардам|сабт нашуда',
    'blood_pressure': r'blood pressure|\bbp\b|давлени|фишори хун|фишор',
    'specialty': r'which (doctor|specialist|specialty)|what (kind of )?(doctor|specialist)|who should i see|к какому врачу|какой врач|специалист|кадом духтур|кадом мутахассис|ба кадом духтур',
}
INTENT_RE = {key: re.compile(pattern, re.IGNORECASE) for key, pattern in INTENTS.items()}


def detect_intents(text):
    found = {key for key, rx in INTENT_RE.items() if rx.search(text or '')}
    if 'today_doses' in found and not re.search(r'dose|took|taken|pill|medicine|tablet|доз|при[её]м|таблет|лекарств',
                                                text or '', re.IGNORECASE):
        found.discard('today_doses')
    return found


# ------------------------------------------------------------------ medication facts

def _when(dt, tz):
    return ldate(dt.astimezone(tz), 'D j M, H:i')


def medication_cards(profile, intents, now=None):
    from apps.medicines.models import Medication
    from apps.reminders import services as reminders
    from apps.reminders.models import DoseEvent
    now = now or timezone.now()
    tz = reminders.user_tz(profile)
    cards = []
    if not intents & {'next_dose', 'today_doses', 'schedule', 'missed'}:
        return cards
    overview = reminders.today_overview(profile, now)
    if 'next_dose' in intents:
        d = overview['next_dose']
        rows = ([gettext('{display_name} — {normalize:f} {unit_label} at {when}').format(display_name=d.medication.display_name, normalize=d.dose_amount.normalize(), unit_label=d.medication.unit_label, when=_when(d.due_at, tz)) + (gettext(' (due now)') if d.state(now) == 'due' else '')]
                if d else [gettext('No upcoming scheduled dose.')])
        cards.append({'kind': 'next_dose', 'title': gettext('Next scheduled dose'), 'rows': rows,
                      'link': module_link('reminders')})
    if 'today_doses' in intents:
        labels = {'taken': gettext('taken'), 'skipped': gettext('skipped'), 'due': gettext('due now — not recorded yet'),
                  'upcoming': gettext('later today'), 'not_recorded': gettext('not recorded')}
        rows = [f'{_when(d.scheduled_for, tz)[-5:]} {d.medication.display_name} — {labels[overview["states"][d.pk]]}'
                for d in overview['doses']] or [gettext('No doses are scheduled today.')]
        c = overview['counts']
        rows.append(gettext('Recorded today: {value} taken, {value2} skipped; {value3} not recorded yet; {value4} later.').format(value=c["taken"], value2=c["skipped"], value3=c["due"] + c["not_recorded"], value4=c["upcoming"]))
        cards.append({'kind': 'today_doses', 'title': gettext('Doses today'), 'rows': rows, 'link': module_link('reminders')})
    if 'schedule' in intents:
        rows = []
        for m in (Medication.objects.filter(user=profile).exclude(status=Medication.Status.COMPLETED)
                  .prefetch_related('schedules').order_by('name')):
            times = ', '.join(f'{s.time_of_day:%H:%M} ({s.dose_amount.normalize():f} {m.unit_label}, '
                              f'{s.weekday_label.lower()})' for s in m.schedules.all()) or gettext('no reminder times')
            rows.append(f'{m.display_name} — {m.get_status_display().lower()}: {times}')
        cards.append({'kind': 'schedule', 'title': gettext('Medicines in your schedule'),
                      'rows': rows or [gettext('No medicines are in the schedule.')], 'link': module_link('medicines')})
    if 'missed' in intents:
        week = now - datetime.timedelta(days=7)
        doses = [d for d in DoseEvent.objects.filter(user=profile, status=DoseEvent.Status.PENDING,
                                                     scheduled_for__gte=week, scheduled_for__lte=now)
                 .select_related('medication').order_by('-scheduled_for') if d.state(now) == 'not_recorded']
        rows = [f'{_when(d.scheduled_for, tz)} — {d.medication.display_name}' for d in doses[:20]]
        rows = rows or [gettext('No reminder in the last 7 days is left unrecorded.')]
        cards.append({'kind': 'missed', 'title': gettext('Reminders not recorded (last 7 days)'), 'rows': rows,
                      'note': gettext('These doses were not marked as taken or skipped. MY HEALTH does not know whether '
                              'they were taken. Nothing is marked automatically.'),
                      'link': module_link('intake_history')})
    return cards


# ------------------------------------------------------------------ blood pressure

def blood_pressure_card(profile, now=None, days=30):
    from apps.health.models import Measurement
    from apps.reminders.services import user_tz
    now = now or timezone.now()
    readings = list(Measurement.objects.filter(user=profile, kind=Measurement.Kind.BLOOD_PRESSURE,
                                               measured_at__gte=now - datetime.timedelta(days=days))
                    .order_by('measured_at'))
    if not readings:
        rows = [gettext('No blood pressure readings in the last {days} days.').format(days=days)]
    else:
        sys_ = [r.value for r in readings]
        dia = [r.value2 for r in readings if r.value2 is not None]
        avg = lambda xs: (sum(xs, Decimal(0)) / len(xs)).quantize(Decimal('1'))  # noqa: E731
        last = readings[-1]
        rows = [gettext('{len} reading(s) in the last {days} days.').format(len=len(readings), days=days),
                gettext('Average: {avg}/{value} mmHg (simple arithmetic mean).').format(avg=avg(sys_), value=avg(dia) if dia else "—"),
                gettext('Lowest systolic {min:.0f}, highest systolic {max:.0f} mmHg.').format(min=min(sys_), max=max(sys_)),
                gettext('Latest: {display_value} mmHg on {when}.').format(display_value=last.display_value, when=ldate(last.measured_at.astimezone(user_tz(profile)), 'j M Y, H:i'))]
    return {'kind': 'blood_pressure', 'title': gettext('Blood pressure summary'), 'rows': rows,
            'note': gettext('A summary of your own readings, not an assessment. Ask your doctor what your targets are.'),
            'link': module_link('blood_pressure')}


# ------------------------------------------------------------------ specialties

SPECIALTY_HINTS = {
    'cardiologist': r'heart|cardi|palpitat|blood pressure|hypertens|сердц|давлени|кардио|дил|фишор',
    'neurologist': r'headache|migraine|numb|dizz|neur|головн\w* бол|мигрен|онемен|головокруж|невролог|сардард|сарчарх|асаб',
    'dermatologist': r'skin|rash|acne|eczema|mole|кож|сып|акне|экзем|родинк|пӯст|доғ|хориш',
    'endocrinologist': r'diabet|thyroid|glucose|sugar|hormon|диабет|щитовид|глюкоз|сахар|гормон|қанд|диабет|ғадуди сипаршакл',
    'gastroenterologist': r'stomach|abdom|digest|bowel|liver|reflux|желуд|живот|пищевар|кишеч|печен|изжог|меъда|шикам|ҷигар|рӯда',
    'pulmonologist': r'lung|cough|asthma|breath|лёгк|легк|каш|астм|дыхан|шуш|сулфа|нафас',
    'ophthalmologist': r'\beye|vision|sight|глаз|зрени|чашм|биноӣ',
    'ent': r'\bear|nose|throat|sinus|ухо|уш|нос|горл|пазух|гӯш|бинӣ|гулӯ',
    'urologist': r'urin|kidney|bladder|prostat|моч|почк|простат|гурда|пешоб|масона',
    'gynecologist': r'pregnan|menstru|gyn|period pain|беремен|менстру|гинек|ҳомила|ҳайз|гинеколог',
    'dentist': r'tooth|teeth|dental|gum|зуб|дёсн|десн|дандон|милк',
    'orthopedist': r'bone|joint|knee|back pain|fracture|кост|сустав|колен|спин|перелом|устухон|буғум|зону|камар',
    'pediatrician': r'my (child|son|daughter|baby)|ребён|ребен|сын|доч|малыш|кӯдак|писарам|духтарам|бачаи ман',
}
SPECIALTY_RE = {code: re.compile(p, re.IGNORECASE) for code, p in SPECIALTY_HINTS.items()}


def specialty_suggestions(text, city, ai_codes=()):
    """Real directory data only: specialty names, counts of listed doctors in
    the city (DEMO counted separately) and a link to the filtered directory."""
    from apps.doctors import services as doctors
    from apps.doctors.models import Specialty
    codes = [code for code, rx in SPECIALTY_RE.items() if rx.search(text or '')]
    codes += [c for c in ai_codes if c not in codes]
    if not codes:
        codes = ['general-practitioner'] if re.search(INTENTS['specialty'], text or '', re.IGNORECASE) else []
    out = []
    for specialty in Specialty.objects.filter(code__in=codes[:5], is_active=True):
        total = demo = None
        if city is not None:
            qs = doctors.doctors_in_city(city).filter(specialties=specialty)
            total = qs.count()
            demo = qs.filter(source__kind='demo').count()
        out.append({'code': specialty.code, 'name': specialty.name,
                    'url': f'{reverse("doctors:list")}?specialty={specialty.pk}',
                    'city': city.name if city else None, 'doctors': total, 'demo_doctors': demo,
                    'from_ai': specialty.code in ai_codes and not SPECIALTY_RE.get(specialty.code, re.compile('$^'))
                    .search(text or '')})
    return out


def specialty_card(items):
    rows = []
    for s in items:
        if s['doctors'] is None:
            rows.append(gettext('{value} — choose your city in your profile to see listed doctors.').format(value=s["name"]))
        elif s['doctors'] == 0:
            rows.append(gettext('{value} — no doctors listed in {value2} yet.').format(value=s["name"], value2=s["city"]))
        else:
            demo = gettext(' ({value} of them DEMO — fictional, not real services)').format(value=s["demo_doctors"]) if s['demo_doctors'] else ''
            rows.append(gettext('{value} — {value2} listed in {value3}{demo}.').format(value=s["name"], value2=s["doctors"], value3=s["city"], demo=demo))
    return {'kind': 'specialties', 'title': gettext('Specialists you could look for'), 'rows': rows,
            'specialties': items,
            'note': gettext('A general pointer, not a referral or diagnosis. Nothing is booked automatically. '
                    'DEMO providers are fictional and do not offer medical services.'),
            'link': module_link('specialties')}
