"""Measurement validation shared by web forms and the REST API.

Bounds only reject values that are almost certainly typing mistakes. They
are not clinical ranges and are never shown as "normal" or "abnormal".
"""

import datetime

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Measurement
from django.utils.translation import gettext

FUTURE_TOLERANCE = datetime.timedelta(minutes=5)
EARLIEST = datetime.datetime(1900, 1, 1, tzinfo=datetime.timezone.utc)

Kind = Measurement.Kind
WHOLE_NUMBER_KINDS = {Kind.BLOOD_PRESSURE, Kind.PULSE, Kind.ACTIVITY}


def _check_range(value, low, high, unit, label):
    if value < low or value > high:
        return gettext('{label} must be between {normalize:f} and {normalize2:f} {unit}.').format(label=label, normalize=low.normalize(), normalize2=high.normalize(), unit=unit)
    return None


def validate_measurement(kind, value, value2=None, measured_at=None):
    """Raise ValidationError({field: message}) if the reading is not plausible."""
    errors = {}
    if kind not in Measurement.SPEC:
        raise ValidationError({'kind': gettext('Choose a measurement type.')})
    unit, low, high, _ = Measurement.SPEC[kind]

    if value is None:
        errors['value'] = gettext('Enter a value.')
    else:
        label = gettext('Systolic pressure') if kind == Kind.BLOOD_PRESSURE else gettext('The value')
        message = _check_range(value, low, high, unit, label)
        if message:
            errors['value'] = message
        elif kind in WHOLE_NUMBER_KINDS and value != value.to_integral_value():
            errors['value'] = gettext('Enter a whole number.')

    if kind == Kind.BLOOD_PRESSURE:
        if value2 is None:
            errors['value2'] = gettext('Enter the diastolic pressure.')
        else:
            low2, high2 = Measurement.DIASTOLIC_RANGE
            message = _check_range(value2, low2, high2, unit, gettext('Diastolic pressure'))
            if message:
                errors['value2'] = message
            elif value2 != value2.to_integral_value():
                errors['value2'] = gettext('Enter a whole number.')
            elif value is not None and 'value' not in errors and value2 >= value:
                errors['value2'] = gettext('Diastolic pressure must be lower than systolic pressure.')

    if measured_at is None:
        errors['measured_at'] = gettext('Enter the date and time of the measurement.')
    elif measured_at > timezone.now() + FUTURE_TOLERANCE:
        errors['measured_at'] = gettext('The measurement time cannot be in the future.')
    elif measured_at < EARLIEST:
        errors['measured_at'] = gettext('Enter a date after 1 January 1900.')

    if errors:
        raise ValidationError(errors)
