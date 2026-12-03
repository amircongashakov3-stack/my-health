"""Fictional DEMO doctors and clinics for trying the module.

Everything is invented and labelled DEMO: names ("DEMO …"), addresses, prices
and schedules. No phone numbers or websites are generated (they could belong to
someone real), no photos, no reviews and no ratings. DEMO doctors are never
verified, have no provider account and cannot receive messages; appointment
requests to them are marked "simulated". Idempotent per city.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from apps.pharmacies.currency import currency_for_country
from apps.pharmacies.models import CityLocation, DataSource

from ..models import Clinic, Doctor, ScheduleBreak, Specialty, WorkingHours

CLINICS = [
    ('hospital', 'DEMO City Hospital', 'hospital', ['general-practitioner', 'surgeon', 'cardiologist', 'neurologist']),
    ('private', 'DEMO Private Clinic Alpha', 'private_clinic', ['general-practitioner', 'dermatologist', 'gynecologist',
                                                                 'endocrinologist']),
    ('public', 'DEMO Public Polyclinic No. 1', 'public_clinic', ['general-practitioner', 'pediatrician', 'ent']),
    ('diagnostic', 'DEMO Diagnostic Centre', 'diagnostic', ['gastroenterologist', 'pulmonologist', 'urologist']),
    ('lab', 'DEMO Laboratory', 'laboratory', []),
    ('dental', 'DEMO Dental Clinic', 'dental', ['dentist', 'orthopedist']),
]
OFFSETS = [(0.010, 0.008), (-0.008, 0.012), (0.004, -0.014), (-0.012, -0.006), (0.015, -0.002), (-0.003, 0.018)]
SERVICES = {'hospital': ['Inpatient care (DEMO)', 'Emergency department (DEMO)'],
            'private': ['Consultations (DEMO)'], 'public': ['Consultations (DEMO)', 'Vaccination (DEMO)'],
            'diagnostic': ['Ultrasound (DEMO)', 'X-ray (DEMO)'], 'lab': ['Blood tests (DEMO)'],
            'dental': ['Dental check-up (DEMO)']}
# code, name, specialties, clinics, languages, price (local units) or None, experience or None, schedule?
DOCTORS = [
    ('gp-1', 'DEMO Dr. Alex Sample', ['general-practitioner'], ['private', 'public'], ['ru', 'en', 'tg'], '150', 12, True),
    ('gp-2', 'DEMO Dr. Sam Example', ['general-practitioner'], ['public'], ['ru'], None, None, True),
    ('cardio', 'DEMO Dr. Jordan Placeholder', ['cardiologist'], ['hospital'], ['ru', 'en'], '300', 20, True),
    ('neuro', 'DEMO Dr. Casey Fictional', ['neurologist'], ['hospital'], ['ru'], '280', 9, False),
    ('peds', 'DEMO Dr. Robin Testcase', ['pediatrician'], ['public'], ['ru', 'tg', 'uz'], '120', 15, True),
    ('gyn', 'DEMO Dr. Morgan Mockup', ['gynecologist'], ['private'], ['ru', 'en'], '250', 11, True),
    ('derm', 'DEMO Dr. Taylor Demo', ['dermatologist'], ['private'], ['en'], '220', None, True),
    ('gastro', 'DEMO Dr. Riley Sample', ['gastroenterologist', 'general-practitioner'], ['diagnostic', 'hospital'],
     ['ru', 'tr'], '260', 18, True),
    ('dent', 'DEMO Dr. Avery Example', ['dentist'], ['dental'], ['ru', 'en', 'tg'], '200', 7, True),
    ('ent', 'DEMO Dr. Quinn Specimen', ['ent'], ['public'], ['ru'], None, 5, True),
]
LOAD_DATE = datetime.datetime(2026, 11, 1, tzinfo=datetime.timezone.utc)


def load_city(city):
    source = DataSource.objects.get(code='demo-providers')
    centre = CityLocation.objects.filter(city=city).first()
    currency = currency_for_country(city.country)
    specialties = {s.code: s for s in Specialty.objects.all()}
    clinics = {}
    for index, (code, name, kind, spec) in enumerate(CLINICS):
        lat = lng = None
        if centre is not None and index < 5:      # the last one has no coordinates on purpose
            lat = (centre.latitude + Decimal(str(OFFSETS[index][0]))).quantize(Decimal('0.000001'))
            lng = (centre.longitude + Decimal(str(OFFSETS[index][1]))).quantize(Decimal('0.000001'))
        clinic, _ = Clinic.objects.update_or_create(source=source, external_id=f'{city.pk}-{code}', defaults=dict(
            name=f'{name} — {city.name}', kind=kind, country=city.country, city=city,
            description='Fictional DEMO facility for trying MY HEALTH. Not a real clinic.',
            address=f'DEMO address {index + 1} (fictional), {city.name}', latitude=lat, longitude=lng,
            phone='', website='', opening_hours='Mo-Fr 08:00-18:00 (DEMO)', services=SERVICES[code],
            is_active=True, data_updated_at=LOAD_DATE))
        clinic.specialties.set([specialties[s] for s in spec if s in specialties])
        clinics[code] = clinic
    tz = city.timezone or 'UTC'
    for code, name, spec, works_at, langs, price, years, schedule in DOCTORS:
        doctor, _ = Doctor.objects.update_or_create(source=source, external_id=f'{city.pk}-{code}', defaults=dict(
            full_name=name, qualifications='Fictional DEMO profile — not a real healthcare professional.',
            experience_years=years, languages=langs,
            consultation_price=Decimal(price) if price else None, currency=currency if price else '',
            description='DEMO doctor for trying appointment requests. Requests are simulated; nothing is booked.',
            accepts_appointments=schedule, accepts_messages=False, appointment_minutes=30, timezone=tz,
            is_active=True, data_updated_at=LOAD_DATE))
        doctor.specialties.set([specialties[s] for s in spec if s in specialties])
        doctor.clinics.set([clinics[c] for c in works_at])
        if schedule and not doctor.working_hours.exists():
            for weekday in range(5):
                WorkingHours.objects.create(doctor=doctor, clinic=clinics[works_at[0]], weekday=weekday,
                                            start_time=datetime.time(9, 0), end_time=datetime.time(17, 0))
                ScheduleBreak.objects.create(doctor=doctor, weekday=weekday, start_time=datetime.time(13, 0),
                                             end_time=datetime.time(14, 0))
    source.last_synced_at = timezone.now()
    source.save(update_fields=['last_synced_at'])
    return len(clinics), len(DOCTORS)
