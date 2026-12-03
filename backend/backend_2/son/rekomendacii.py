"""Vozrast calculation and age-based sleep-duration recommendations (deterministic, no AI).

Sources (verified 2026-12-01, see docs/sleep-recovery.md for citations and limitations):
* AASM 2016 pediatric consensus (Paruthi et al., J Clin Sleep Med 12(6):785–786; endorsed by the AAP):
  4–12 months 12–16 h, 1–2 y 11–14 h, 3–5 y 10–13 h (all per 24 h INCLUDING naps), 6–12 y 9–12 h,
  13–18 y 8–10 h. No recommendation for infants younger than 4 months.
* AASM/SRS 2015 adult consensus (Watson et al., Sleep 38(6):843–844): adults 18–60 should sleep
  7 hours or more per night — a MINIMUM only, no maximum.
* CDC "How Much Sleep Do I Need?" table: 18–60 y "7 or more", 61–64 y 7–9 h, 65+ y 7–8 h
  (the 61+ ranges come from the National Sleep Foundation).
* National Sleep Foundation 2015 (Hirshkowitz et al., Sleep Health 1(1):40–43): newborns 0–3 months
  14–17 h; young adults 18–25 and adults 26–64 7–9 h (used ONLY as a planning range, labelled as NSF).

Boundaries: AASM teens are 13–18 and adults 18+; here 18-year-olds are adults (CDC/AASM adult
guidance), teens are 13–17. Height, weight, sex and activity never change the numbers.
"""

import datetime
from dataclasses import dataclass, field

from django.utils import timezone
from django.utils.translation import gettext_lazy

ISTOCHNIKI = {
    'aasm_peds_2016': 'AASM 2016 pediatric consensus (endorsed by AAP)',
    'aasm_srs_2015': 'AASM/SRS 2015 adult consensus',
    'cdc': 'CDC — How Much Sleep Do I Need?',
    'nsf_2015': 'National Sleep Foundation 2015',
}
VERSIYA_REKOMENDACIY = '2026-12-01'


@dataclass(frozen=True)
class Vozrast:
    years: int
    months: int
    days: int

    def label(self):
        from django.utils.translation import ngettext
        if self.years >= 2:
            return ngettext('%(n)s year', '%(n)s years', self.years) % {'n': self.years}
        if self.months >= 1:
            return ngettext('%(n)s month', '%(n)s months', self.months) % {'n': self.months}
        weeks = self.days // 7
        if weeks >= 1:
            return ngettext('%(n)s week', '%(n)s weeks', weeks) % {'n': weeks}
        return ngettext('%(n)s day', '%(n)s days', self.days) % {'n': self.days}


def segodnya(profile, now=None):
    from apps.reminders.services import user_tz
    return (now or timezone.now()).astimezone(user_tz(profile)).date()


def vozrast_na_datu(birth, day):
    """Completed age on ``day``. A 29 February birthday is completed on 1 March in common years
    (same rule as Family Health). A month is complete when the same day number is reached."""
    if birth is None or day < birth:
        return None
    years = day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))
    months = (day.year - birth.year) * 12 + day.month - birth.month - (day.day < birth.day)
    return Vozrast(years=years, months=months, days=(day - birth).days)


def rasschitat_vozrast(profile, now=None):
    return vozrast_na_datu(getattr(profile, 'birth_date', None), segodnya(profile, now))


@dataclass(frozen=True)
class Rekomendaciya:
    category: str
    label: object
    min_hours: float | None
    max_hours: float | None
    plan_min: float
    plan_max: float
    sources: tuple
    includes_naps: bool
    schedule_supported: bool
    notes: tuple = field(default_factory=tuple)

    @property
    def min_minutes(self):
        return None if self.min_hours is None else int(self.min_hours * 60)

    @property
    def max_minutes(self):
        return None if self.max_hours is None else int(self.max_hours * 60)

    def range_label(self):
        from django.utils.translation import gettext
        if self.min_hours is None:
            return gettext('No general recommendation')
        if self.max_hours is None:
            return gettext('%(min)s hours or more') % {'min': _h(self.min_hours)}
        return gettext('%(min)s–%(max)s hours') % {'min': _h(self.min_hours), 'max': _h(self.max_hours)}

    def default_target_minutes(self):
        mid = (self.plan_min + self.plan_max) / 2 * 60
        return int(round(mid / 30) * 30)


def _h(value):
    return f'{value:g}'


KATEGORII = {
    'newborn': gettext_lazy('Newborn (0–3 months)'),
    'infant': gettext_lazy('Infant (4–11 months)'),
    'toddler': gettext_lazy('Toddler (1–2 years)'),
    'preschool': gettext_lazy('Preschool child (3–5 years)'),
    'school': gettext_lazy('School-age child (6–12 years)'),
    'teen': gettext_lazy('Teenager (13–17 years)'),
    'young_adult': gettext_lazy('Young adult (18–25 years)'),
    'adult': gettext_lazy('Adult (26–64 years)'),
    'older_adult': gettext_lazy('Older adult (65+ years)'),
}

NAPS_NOTE = gettext_lazy('Total sleep in 24 hours, including naps.')
NSF_NOTE = gettext_lazy('The medical recommendation is a minimum of 7 hours. The 7–9 hour planning range comes from '
                        'the National Sleep Foundation and is shown only to help you choose a personal target.')
NEWBORN_NOTE = gettext_lazy('The AASM gives no recommendation for babies younger than 4 months because sleep varies '
                            'widely; the National Sleep Foundation range is shown for information. Follow your '
                            "paediatrician's advice.")


def rekomendaciya_dlya_vozrasta(age):
    """Rekomendaciya for an ``Age`` (None when the age is unknown)."""
    if age is None:
        return None
    y, m = age.years, age.months
    if m < 4:
        return Rekomendaciya('newborn', KATEGORII['newborn'], 14, 17, 14, 17, ('nsf_2015',), True, False,
                              (NEWBORN_NOTE, NAPS_NOTE))
    if y < 1:
        return Rekomendaciya('infant', KATEGORII['infant'], 12, 16, 12, 16, ('aasm_peds_2016', 'cdc'), True, False,
                              (NAPS_NOTE,))
    if y < 3:
        return Rekomendaciya('toddler', KATEGORII['toddler'], 11, 14, 11, 14, ('aasm_peds_2016', 'cdc'), True,
                              False, (NAPS_NOTE,))
    if y < 6:
        return Rekomendaciya('preschool', KATEGORII['preschool'], 10, 13, 10, 13, ('aasm_peds_2016', 'cdc'), True,
                              False, (NAPS_NOTE,))
    if y < 13:
        return Rekomendaciya('school', KATEGORII['school'], 9, 12, 9, 12, ('aasm_peds_2016', 'cdc'), False, True)
    if y < 18:
        return Rekomendaciya('teen', KATEGORII['teen'], 8, 10, 8, 10, ('aasm_peds_2016', 'cdc'), False, True)
    if y < 26:
        return Rekomendaciya('young_adult', KATEGORII['young_adult'], 7, None, 7, 9,
                              ('aasm_srs_2015', 'cdc', 'nsf_2015'), False, True, (NSF_NOTE,))
    if y <= 60:
        return Rekomendaciya('adult', KATEGORII['adult'], 7, None, 7, 9, ('aasm_srs_2015', 'cdc', 'nsf_2015'),
                              False, True, (NSF_NOTE,))
    if y < 65:
        return Rekomendaciya('adult', KATEGORII['adult'], 7, 9, 7, 9, ('cdc', 'nsf_2015'), False, True)
    return Rekomendaciya('older_adult', KATEGORII['older_adult'], 7, 8, 7, 8, ('cdc', 'nsf_2015'), False, True)


def rekomendaciya_na_datu(profile, day):
    """For historical comparisons: the recommendation for the profile's age on ``day``."""
    return rekomendaciya_dlya_vozrasta(vozrast_na_datu(getattr(profile, 'birth_date', None), day))


def sravnit_s_normoy(minutes, rec):
    """'below' | 'within' | 'above' | None — compared with the MEDICAL range only.
    'above' is possible only where the source gives a maximum."""
    if rec is None or rec.min_minutes is None or minutes is None:
        return None
    if minutes < rec.min_minutes:
        return 'below'
    if rec.max_minutes is not None and minutes > rec.max_minutes:
        return 'above'
    return 'within'


def cel_v_minutah(plan, rec):
    """The personal planning target: the user's choice if it lies in the planning range, else the middle."""
    if rec is None:
        return None
    lo, hi = int(rec.plan_min * 60), int(rec.plan_max * 60)
    chosen = getattr(plan, 'target_minutes', None)
    if chosen and lo <= chosen <= hi:
        return chosen
    return rec.default_target_minutes()


def varianty_celi(rec):
    if rec is None:
        return []
    out, m = [], int(rec.plan_min * 60)
    while m <= int(rec.plan_max * 60):
        out.append(m)
        m += 15
    return out


def _vremya_v_poyase(day, t, tz):
    """Aware datetime for a local wall time; a time inside a DST gap moves to the next real instant."""
    naive = datetime.datetime.combine(day, t)
    return naive.replace(tzinfo=tz, fold=0).astimezone(datetime.timezone.utc).astimezone(tz)


@dataclass(frozen=True)
class Raspisanie:
    wake: datetime.datetime
    onset: datetime.datetime
    bedtime: datetime.datetime
    onset_earliest: datetime.datetime | None
    onset_latest: datetime.datetime
    target_minutes: int
    daytime: bool


def raschet_raspisaniya(profile, plan, rec, now=None):
    """Next sleep period that ends at the preferred wake time. None when the wake time is not set,
    the age is unknown, or the age group is too young for a bedtime calculator."""
    if plan is None or plan.wake_time is None or rec is None or not rec.schedule_supported:
        return None
    from apps.reminders.services import user_tz
    tz = user_tz(profile)
    now = (now or timezone.now()).astimezone(tz)
    wake = _vremya_v_poyase(now.date(), plan.wake_time, tz)
    if wake <= now:
        wake = _vremya_v_poyase(now.date() + datetime.timedelta(days=1), plan.wake_time, tz)
    target = cel_v_minutah(plan, rec)
    utc_wake = wake.astimezone(datetime.timezone.utc)
    onset = (utc_wake - datetime.timedelta(minutes=target)).astimezone(tz)
    bedtime = (onset - datetime.timedelta(minutes=plan.fall_asleep_minutes or 0)).astimezone(tz)
    latest = (utc_wake - datetime.timedelta(minutes=int(rec.plan_min * 60))).astimezone(tz)
    earliest = (utc_wake - datetime.timedelta(minutes=int(rec.plan_max * 60))).astimezone(tz)
    daytime = 6 <= onset.hour < 18
    return Raspisanie(wake, onset, bedtime, earliest, latest, target, daytime)
