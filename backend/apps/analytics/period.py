"""Reporting periods: presets or a validated custom range, in the profile's
time zone. Days are whole local days (start 00:00 → end 24:00)."""

import datetime
from dataclasses import dataclass

from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext, gettext_lazy
from apps.core.i18n import ldate

PRESETS = {'7d': (gettext_lazy('Last 7 days'), 7), '30d': (gettext_lazy('Last 30 days'), 30), '90d': (gettext_lazy('Last 90 days'), 90),
           '6m': (gettext_lazy('Last 6 months'), 183), '12m': (gettext_lazy('Last 12 months'), 365)}
DEFAULT = '30d'
MAX_CUSTOM_DAYS = 3 * 366          # export/query limit


class PeriodError(ValueError):
    pass


@dataclass
class Period:
    key: str
    label: str
    start: datetime.date
    end: datetime.date
    tz: datetime.tzinfo

    @property
    def start_dt(self):
        return datetime.datetime.combine(self.start, datetime.time.min).replace(tzinfo=self.tz)

    @property
    def end_dt(self):
        """Exclusive: midnight after the last day."""
        return datetime.datetime.combine(self.end + datetime.timedelta(days=1), datetime.time.min).replace(tzinfo=self.tz)

    @property
    def days(self):
        return (self.end - self.start).days + 1

    def previous(self):
        """The period of the same length right before this one (for comparisons)."""
        end = self.start - datetime.timedelta(days=1)
        return Period('previous', gettext('Previous period'), end - datetime.timedelta(days=self.days - 1), end, self.tz)

    def as_dict(self):
        return {'key': self.key, 'label': self.label, 'start': self.start.isoformat(), 'end': self.end.isoformat(),
                'days': self.days, 'timezone': str(self.tz)}


def profile_tz(profile):
    from apps.reminders.services import user_tz
    return user_tz(profile)


def parse(params, profile, now=None):
    """From GET/query params: ``period`` = preset key or ``custom`` with
    ``start``/``end`` (YYYY-MM-DD). Raises PeriodError with a safe message."""
    tz = profile_tz(profile)
    today = (now or timezone.now()).astimezone(tz).date()
    key = (params.get('period') or DEFAULT).strip()
    if key in PRESETS:
        label, days = PRESETS[key]
        return Period(key, label, today - datetime.timedelta(days=days - 1), today, tz)
    if key != 'custom':
        raise PeriodError(gettext('Unknown period.'))
    try:
        start, end = parse_date(params.get('start') or ''), parse_date(params.get('end') or '')
    except ValueError:
        start = end = None
    if start is None or end is None:
        raise PeriodError(gettext('Give a start and an end date (YYYY-MM-DD).'))
    if start > end:
        raise PeriodError(gettext('The start date must not be after the end date.'))
    if end > today:
        raise PeriodError(gettext('The end date cannot be in the future.'))
    if (end - start).days + 1 > MAX_CUSTOM_DAYS:
        raise PeriodError(gettext('Choose at most {MAX_CUSTOM_DAYS} days.').format(MAX_CUSTOM_DAYS=MAX_CUSTOM_DAYS))
    return Period('custom', f'{ldate(start)} – {ldate(end)}', start, end, tz)
