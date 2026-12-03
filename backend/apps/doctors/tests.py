"""Stage 10 — Doctors & Clinics. Synthetic data only; no network; no paid AI."""

import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import City
from apps.core.models import AuditLog
from apps.family import services as family_services
from apps.family.tests import add_child, share
from apps.pharmacies.models import DataSource

from . import scheduling, services
from .forms import HoursForm, ProviderProfileForm
from .models import (Appointment, AppointmentEvent, Clinic, Conversation, Doctor, Message, ProviderApplication,
                     Review, ReviewReport, ScheduleBreak, Specialty, TimeOff, VerificationRecord, WorkingHours)
from .sources import demo, osm

User = get_user_model()
PASSWORD = 'Blue-Harbor-Lantern-42'
UTC = datetime.timezone.utc


def make_user(email, city=None, **extra):
    return User.objects.create_user(email=email, password=PASSWORD, first_name=email.split('@')[0].title(),
                                    last_name='Synthetic', timezone='UTC', city=city,
                                    country=city.country if city else None, **extra)


def manual():
    return DataSource.objects.get(code='manual-providers')


def make_clinic(city, name='Synthetic Clinic', source=None, kind='private_clinic', lat='38.560000', lng='68.780000'):
    return Clinic.objects.create(source=source or manual(), external_id=f'{city.pk}-{name}', name=name, kind=kind,
                                 country=city.country, city=city, address='Synthetic street 1',
                                 latitude=Decimal(lat) if lat else None, longitude=Decimal(lng) if lng else None,
                                 data_updated_at=timezone.now())


def make_doctor(clinic, name='Dr. Synthetic One', price='100', currency='TJS', tz='UTC', user=None, hours=True,
                specialty='cardiologist', languages=('ru',), source=None, minutes=30, **extra):
    doctor = Doctor.objects.create(source=source or clinic.source, external_id=f'd-{name}', full_name=name,
                                   consultation_price=Decimal(price) if price else None,
                                   currency=currency if price else '', timezone=tz, languages=list(languages),
                                   appointment_minutes=minutes, data_updated_at=timezone.now(), **extra)
    doctor.clinics.add(clinic)
    doctor.specialties.add(Specialty.objects.get(code=specialty))
    if user is not None:
        Doctor.objects.filter(pk=doctor.pk).update(user=user)
        doctor.refresh_from_db()
    if hours:
        for weekday in range(7):
            WorkingHours.objects.create(doctor=doctor, clinic=clinic, weekday=weekday,
                                        start_time=datetime.time(9), end_time=datetime.time(17))
            ScheduleBreak.objects.create(doctor=doctor, weekday=weekday, start_time=datetime.time(13),
                                         end_time=datetime.time(14))
    return doctor


def slot_at(doctor, days=3, hour=10, minute=0, weekday_only=False):
    day = timezone.now().astimezone(doctor.tz).date() + datetime.timedelta(days=days)
    while weekday_only and day.weekday() >= 5:   # DEMO providers work Mon–Fri: independent of today's date
        day += datetime.timedelta(days=1)
    return datetime.datetime.combine(day, datetime.time(hour, minute), doctor.tz)


class Base(TestCase):
    def setUp(self):
        self.city = City.objects.select_related('country').get(name='Dushanbe')
        self.other_city = City.objects.select_related('country').get(name='Berlin')
        self.patient = make_user('patient@example.test', self.city)
        self.stranger = make_user('stranger@example.test', self.city)
        self.provider_user = make_user('provider@example.test', self.city)
        self.staff = make_user('staff@example.test', self.city, is_staff=True)
        self.clinic = make_clinic(self.city)
        self.doctor = make_doctor(self.clinic, user=self.provider_user)
        self.client.force_login(self.patient)

    def request(self, patient=None, doctor=None, when=None, actor=None):
        patient = patient or self.patient
        doctor = doctor or self.doctor
        return services.request_appointment(patient, actor or patient, doctor, when or slot_at(doctor))

    def confirm(self, appointment):
        return services.change_status(appointment, 'confirmed', self.provider_user, 'provider')

    def completed(self, patient=None):
        a = self.request(patient=patient)
        self.confirm(a)
        later = a.starts_at + datetime.timedelta(minutes=5)
        return services.change_status(a, 'completed', self.provider_user, 'provider', now=later)

    def api(self, user=None):
        client = APIClient()
        client.force_login(user or self.patient)
        return client


# ====================================================================== directory

class DirectoryTests(Base):
    def test_initial_specialties_seeded_and_configurable(self):
        codes = set(Specialty.objects.values_list('code', flat=True))
        for code in ('general-practitioner', 'cardiologist', 'neurologist', 'pediatrician', 'gynecologist',
                     'dermatologist', 'endocrinologist', 'gastroenterologist', 'ophthalmologist', 'dentist',
                     'urologist', 'ent', 'orthopedist', 'surgeon', 'pulmonologist'):
            self.assertIn(code, codes)
        self.assertEqual(Specialty.objects.count(), 15)
        Specialty.objects.filter(code='surgeon').update(is_active=False)
        self.assertNotIn('surgeon', [s.code for s in services.specialties()])
        names = [s['code'] for s in self.api().get('/api/v1/specialties/').json()['results']]
        self.assertNotIn('surgeon', names)

    def test_city_isolation_web_and_api(self):
        berlin = make_clinic(self.other_city, 'Berlin Synthetic Clinic')
        make_doctor(berlin, name='Dr. Berlin Only', currency='EUR')
        page = self.client.get(reverse('doctors:list'))
        self.assertContains(page, 'Dr. Synthetic One')
        self.assertNotContains(page, 'Dr. Berlin Only')
        data = self.api().get('/api/v1/doctors/').json()
        self.assertEqual([d['full_name'] for d in data['results']], ['Dr. Synthetic One'])
        data = self.api().get(f'/api/v1/doctors/?city={self.other_city.pk}').json()
        self.assertEqual([d['full_name'] for d in data['results']], ['Dr. Berlin Only'])
        clinics = self.api().get('/api/v1/clinics/').json()['results']
        self.assertEqual([c['name'] for c in clinics], ['Synthetic Clinic'])
        self.assertEqual(self.api().get('/api/v1/doctors/?city=abc').status_code, 400)

    def test_no_city_shows_choose_city(self):
        nobody = make_user('nocity@example.test')
        self.client.force_login(nobody)
        self.assertContains(self.client.get(reverse('doctors:list')), 'Which city are you in?')
        self.assertEqual(self.api(nobody).get('/api/v1/doctors/').status_code, 400)

    def test_search_filters(self):
        cheap = make_doctor(self.clinic, name='Dr. Cheap Gp', price='50', specialty='general-practitioner',
                            languages=('en', 'tg'))
        unknown = make_doctor(self.clinic, name='Dr. Unknown Price', price=None, specialty='general-practitioner')
        api = self.api()
        names = lambda q: [d['full_name'] for d in api.get('/api/v1/doctors/' + q).json()['results']]  # noqa: E731
        self.assertEqual(names('?q=cheap'), ['Dr. Cheap Gp'])
        self.assertEqual(names('?q=synthetic clinic'), sorted(['Dr. Cheap Gp', 'Dr. Synthetic One',
                                                                'Dr. Unknown Price']))
        self.assertEqual(names('?specialty=general-practitioner'), ['Dr. Cheap Gp', 'Dr. Unknown Price'])
        self.assertEqual(names('?language=en'), ['Dr. Cheap Gp'])
        self.assertEqual(names('?max_price=60'), ['Dr. Cheap Gp'])               # unknown price never matches
        self.assertEqual(names('?sort=price'), ['Dr. Cheap Gp', 'Dr. Synthetic One', 'Dr. Unknown Price'])
        self.assertEqual(names('?sort=price_desc'), ['Dr. Synthetic One', 'Dr. Cheap Gp', 'Dr. Unknown Price'])
        self.assertEqual(api.get('/api/v1/doctors/?specialty=nope').status_code, 400)
        self.assertEqual(api.get('/api/v1/doctors/?max_price=-1').status_code, 400)
        self.assertEqual(api.get('/api/v1/doctors/?verified=yes').status_code, 400)
        self.assertEqual(names('?verified=1'), [])
        services.verify(self.staff, doctor=cheap, method='registry', reference='REG-1')
        self.assertEqual(names('?verified=1'), ['Dr. Cheap Gp'])
        web = self.client.get(reverse('doctors:list'), {'max_price': '60'})
        self.assertContains(web, 'Dr. Cheap Gp')
        self.assertNotContains(web, unknown.full_name)

    def test_unknown_values_are_shown_as_unknown(self):
        make_doctor(self.clinic, name='Dr. Unknown Price', price=None, hours=False)
        page = self.client.get(reverse('doctors:list'))
        self.assertContains(page, 'Price unknown')
        self.assertContains(page, 'No rating yet')
        data = self.api().get('/api/v1/doctors/').json()['results']
        row = next(d for d in data if d['full_name'] == 'Dr. Unknown Price')
        self.assertIsNone(row['consultation_price'])
        self.assertIsNone(row['rating'])
        doctor = Doctor.objects.get(full_name='Dr. Unknown Price')
        self.assertContains(self.client.get(reverse('doctors:doctor', args=[doctor.pk])), 'Availability unknown')
        avail = self.api().get(f'/api/v1/doctors/{doctor.pk}/availability/').json()
        self.assertFalse(avail['has_schedule'])
        self.assertEqual(avail['slots'], [])

    def test_pagination(self):
        for i in range(25):
            make_doctor(self.clinic, name=f'Dr. Page {i:02d}', hours=False)
        data = self.api().get('/api/v1/doctors/').json()
        self.assertEqual((data['count'], len(data['results']), data['pages']), (26, 20, 2))
        self.assertEqual(len(self.api().get('/api/v1/doctors/?page=2').json()['results']), 6)
        self.assertEqual(self.api().get('/api/v1/doctors/?page=9').status_code, 404)
        self.assertContains(self.client.get(reverse('doctors:list')), 'Page 1 of 2')

    def test_clinic_directory_map_and_directions(self):
        make_clinic(self.city, 'Synthetic Lab', kind='laboratory', lat=None, lng=None)
        page = self.client.get(reverse('doctors:clinic_map'))
        self.assertEqual(page.context['clinic_count'], 2)
        self.assertEqual(len(page.context['map_config']['points']), 1)            # only with coordinates
        self.assertContains(page, 'not on the map (no coordinates)')
        labs = self.api().get('/api/v1/clinics/?kind=laboratory').json()['results']
        self.assertEqual([c['name'] for c in labs], ['Synthetic Lab'])
        self.assertEqual(self.api().get('/api/v1/clinics/?kind=castle').status_code, 400)
        detail = self.client.get(reverse('doctors:clinic', args=[self.clinic.pk]))
        self.assertContains(detail, 'https://www.openstreetmap.org/directions?to=38.560000%2C68.780000')
        self.assertContains(detail, 'Registered in MY HEALTH')
        self.assertContains(detail, 'Not verified')

    def test_osm_import_offline_and_labelled(self):
        payload = {'elements': [
            {'type': 'node', 'id': 1, 'lat': 38.5, 'lon': 68.7, 'tags': {'amenity': 'hospital', 'name': 'OSM Hospital'}},
            {'type': 'way', 'id': 2, 'center': {'lat': 38.6, 'lon': 68.8},
             'tags': {'amenity': 'dentist', 'name': 'OSM Dental', 'website': 'javascript:alert(1)'}},
            {'type': 'node', 'id': 3, 'tags': {'healthcare': 'laboratory', 'name': 'OSM Lab'}},
            {'type': 'node', 'id': 4, 'tags': {'amenity': 'cafe', 'name': 'Not medical'}},
            {'type': 'node', 'id': 5, 'tags': {'amenity': 'clinic'}},
        ]}
        self.assertEqual(osm.import_payload(self.city, payload), (3, 0, 0))
        self.assertEqual(osm.import_payload(self.city, payload), (0, 3, 0))        # idempotent
        dental = Clinic.objects.get(name='OSM Dental')
        self.assertEqual((dental.kind, dental.website), ('dental', ''))
        self.assertEqual(dental.verification_status, 'unverified')
        self.assertFalse(Clinic.objects.get(name='OSM Lab').has_location)
        page = self.client.get(reverse('doctors:clinic', args=[dental.pk]))
        self.assertContains(page, 'OpenStreetMap')
        self.assertContains(page, 'Not verified')

    def test_demo_providers_loader(self):
        out = StringIO()
        call_command('load_demo_providers', '--city', self.city.name, stdout=out)
        call_command('load_demo_providers', '--city', self.city.name, stdout=out)   # idempotent
        demo_doctors = Doctor.objects.filter(source__code='demo-providers')
        self.assertEqual(demo_doctors.count(), len(demo.DOCTORS))
        self.assertTrue(all(d.full_name.startswith('DEMO ') for d in demo_doctors))
        self.assertFalse(demo_doctors.filter(verification_status='verified').exists())
        self.assertFalse(demo_doctors.filter(user__isnull=False).exists())
        self.assertFalse(demo_doctors.filter(accepts_messages=True).exists())
        self.assertFalse(Review.objects.exists())
        self.assertTrue(demo_doctors.filter(consultation_price__isnull=True).exists())  # unknown stays unknown
        self.assertFalse(Clinic.objects.filter(source__code='demo-providers').exclude(phone='').exists())
        page = self.client.get(reverse('doctors:list'))
        self.assertContains(page, 'DEMO providers.')
        d = demo_doctors.first()
        with self.assertRaises(services.DoctorsError):
            services.verify(self.staff, doctor=d, method='registry', reference='X')
        self.assertFalse(services.can_message(d))

    def test_directory_never_exposes_patients(self):
        self.completed()
        a = Appointment.objects.get()
        services.create_review(self.patient, self.patient, a, 5, 'Synthetic comment')
        for url in ('/api/v1/doctors/', f'/api/v1/doctors/{self.doctor.pk}/', f'/api/v1/doctors/{self.doctor.pk}/reviews/',
                    f'/api/v1/clinics/{self.clinic.pk}/', f'/api/v1/clinics/{self.clinic.pk}/reviews/',
                    f'/api/v1/doctors/{self.doctor.pk}/availability/'):
            body = self.api(self.stranger).get(url).content.decode()
            self.assertNotIn('patient@example.test', body)
            self.assertNotIn('Patient', body)
            self.assertNotIn('"patient', body)
        self.client.force_login(self.stranger)
        detail = self.client.get(reverse('doctors:doctor', args=[self.doctor.pk]))
        self.assertContains(detail, 'patient (name not shown)')
        self.assertNotContains(detail, 'patient@example.test')
        self.assertNotIn('provider@example.test', self.api(self.stranger).get(f'/api/v1/doctors/{self.doctor.pk}/')
                         .content.decode())

    def test_anonymous_and_put(self):
        self.assertEqual(APIClient().get('/api/v1/doctors/').status_code, 403)
        self.assertEqual(Client().get(reverse('doctors:list')).status_code, 302)
        self.assertEqual(self.api().put(f'/api/v1/doctors/{self.doctor.pk}/', {}).status_code, 405)
        self.assertEqual(self.api().put('/api/v1/appointments/1/', {}).status_code, 405)

    def test_xss_escaped(self):
        evil = make_doctor(self.clinic, name='<script>alert(1)</script>', hours=False)
        for url in (reverse('doctors:list'), reverse('doctors:doctor', args=[evil.pk]),
                    reverse('doctors:clinic', args=[self.clinic.pk])):
            page = self.client.get(url).content.decode()
            self.assertNotIn('<script>alert(1)</script>', page)
            self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)

    def test_all_directory_pages_render(self):
        for url in (reverse('doctors:list'), reverse('doctors:clinics'), reverse('doctors:clinic_map'),
                    reverse('doctors:specialties'), reverse('doctors:doctor', args=[self.doctor.pk]),
                    reverse('doctors:clinic', args=[self.clinic.pk])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(reverse('doctors:doctor', args=[9999])).status_code, 404)
        self.assertEqual(self.client.get(reverse('doctors:photo', args=[self.doctor.pk])).status_code, 404)


# ====================================================================== scheduling

class SchedulingTests(Base):
    def test_slots_only_from_configured_schedule(self):
        day = slot_at(self.doctor).date()
        slots = scheduling.day_slots(self.doctor, day)
        times = [s.starts_at.astimezone(self.doctor.tz).time() for s in slots]
        self.assertEqual(times[0], datetime.time(9))
        self.assertEqual(times[-1], datetime.time(16, 30))
        self.assertNotIn(datetime.time(13), times)                                  # break
        self.assertNotIn(datetime.time(13, 30), times)
        self.assertEqual(len(times), 14)
        bare = make_doctor(self.clinic, name='Dr. No Hours', hours=False)
        self.assertEqual(scheduling.day_slots(bare, day), [])

    def test_time_off_past_and_window(self):
        day = slot_at(self.doctor).date()
        TimeOff.objects.create(doctor=self.doctor, start_date=day, end_date=day)
        self.assertEqual(scheduling.day_slots(self.doctor, day), [])
        today = timezone.now().date()
        self.assertEqual(scheduling.day_slots(self.doctor, today - datetime.timedelta(days=1)), [])
        self.assertEqual(scheduling.day_slots(self.doctor, today + datetime.timedelta(days=91)), [])

    def test_lead_time(self):
        now = datetime.datetime.combine(slot_at(self.doctor).date(), datetime.time(9, 50), UTC)
        times = [s.starts_at.time() for s in scheduling.day_slots(self.doctor, now.date(), now=now)]
        self.assertNotIn(datetime.time(10, 30), times)                               # < 1 h ahead
        self.assertIn(datetime.time(11), times)

    def test_timezone_aware_slots(self):
        local = make_doctor(self.clinic, name='Dr. Dushanbe Time', tz='Asia/Dushanbe')
        day = slot_at(local).date()
        first = scheduling.day_slots(local, day)[0]
        self.assertEqual(first.starts_at.astimezone(UTC).time(), datetime.time(4))   # UTC+5
        self.assertIsNotNone(scheduling.find_slot(local, first.starts_at))
        self.assertIsNone(scheduling.find_slot(local, first.starts_at.replace(tzinfo=None)))   # naive refused

    def test_dst_gap_is_skipped(self):
        berlin = make_doctor(self.clinic, name='Dr. Berlin Dst', tz='Europe/Berlin', hours=False)
        WorkingHours.objects.create(doctor=berlin, weekday=6, start_time=datetime.time(1), end_time=datetime.time(4))
        gap_day = datetime.date(2027, 3, 28)                                         # clocks jump 02:00 → 03:00
        now = datetime.datetime(2027, 3, 20, tzinfo=UTC)
        local = [s.starts_at.astimezone(berlin.tz).strftime('%H:%M') for s in scheduling.day_slots(berlin, gap_day, now)]
        self.assertEqual(local, ['01:00', '01:30', '03:00', '03:30'])

    def test_confirmed_blocks_requested_does_not(self):
        when = slot_at(self.doctor)
        a = self.request(when=when)
        self.assertIsNotNone(scheduling.find_slot(self.doctor, when))
        other = self.request(patient=self.stranger, when=when)                       # still requestable
        self.confirm(a)
        self.assertIsNone(scheduling.find_slot(self.doctor, when))
        with self.assertRaises(ValidationError):
            self.request(patient=make_user('third@example.test'), when=when)
        services.change_status(a, 'cancelled', self.patient, 'patient')
        self.assertIsNotNone(scheduling.find_slot(self.doctor, when))                # cancelled frees it
        self.confirm(other)

    def test_schedule_validation(self):
        form = HoursForm({'weekday': 0, 'start_time': '12:00', 'end_time': '09:00'})
        self.assertFalse(form.is_valid())
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkingHours.objects.create(doctor=self.doctor, weekday=0, start_time=datetime.time(12),
                                        end_time=datetime.time(9))
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkingHours.objects.create(doctor=self.doctor, weekday=9, start_time=datetime.time(9),
                                        end_time=datetime.time(12))
        with self.assertRaises(IntegrityError), transaction.atomic():
            TimeOff.objects.create(doctor=self.doctor, start_date=datetime.date(2027, 1, 5),
                                   end_date=datetime.date(2027, 1, 1))


# ====================================================================== appointments

class AppointmentTests(Base):
    def test_request_is_not_confirmed(self):
        a = self.request()
        self.assertEqual(a.status, 'requested')
        self.assertFalse(a.is_simulated)
        self.assertEqual(AppointmentEvent.objects.get(appointment=a).to_status, 'requested')
        page = self.client.get(reverse('appointments:detail', args=[a.pk]))
        self.assertContains(page, 'Requested — not confirmed')
        self.assertContains(page, 'Not confirmed yet.')
        self.assertNotContains(page, 'Confirmed by the provider')
        data = self.api().get(f'/api/v1/appointments/{a.pk}/').json()
        self.assertEqual((data['status'], data['confirmed']), ('requested', False))
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.APPOINTMENT, metadata__step='request').exists())

    def test_web_request_flow(self):
        when = slot_at(self.doctor)
        page = self.client.get(reverse('appointments:new'), {'doctor': self.doctor.pk, 'date': when.date().isoformat()})
        self.assertContains(page, when.astimezone(UTC).isoformat())
        r = self.client.post(reverse('appointments:new'), {'doctor': self.doctor.pk, 'starts_at': when.isoformat(),
                                                           'kind': 'consultation', 'reason': 'Synthetic',
                                                           '_profile': 'self'})
        a = Appointment.objects.get()
        self.assertRedirects(r, reverse('appointments:detail', args=[a.pk]))
        self.assertEqual((a.patient, a.created_by), (self.patient, self.patient))
        self.assertContains(self.client.get(reverse('appointments:list')), 'Dr. Synthetic One')

    def test_demo_request_is_simulated(self):
        demo.load_city(self.city)
        d = Doctor.objects.filter(source__code='demo-providers', accepts_appointments=True).first()
        a = self.request(doctor=d, when=scheduling.day_slots(d, slot_at(d, weekday_only=True).date())[0].starts_at)
        self.assertTrue(a.is_simulated)
        page = self.client.get(reverse('appointments:detail', args=[a.pk]))
        self.assertContains(page, 'Simulated')
        self.assertContains(page, 'the request is simulated')
        self.assertTrue(self.api().get(f'/api/v1/appointments/{a.pk}/').json()['is_simulated'])

    def test_invalid_dates_rejected(self):
        bad = [slot_at(self.doctor, hour=10, minute=10), slot_at(self.doctor, hour=13), slot_at(self.doctor, hour=18),
               slot_at(self.doctor, days=-1), slot_at(self.doctor, days=120)]
        for when in bad:
            with self.assertRaises(ValidationError, msg=when):
                self.request(when=when)
        with self.assertRaises(ValidationError):
            services.request_appointment(self.patient, self.patient, self.doctor, slot_at(self.doctor).replace(tzinfo=None))
        r = self.api().post('/api/v1/appointments/', {'doctor': self.doctor.pk, 'starts_at': '2027-01-01T10:00:00'},
                            format='json')
        self.assertEqual(r.status_code, 400)
        r = self.api().post('/api/v1/appointments/', {'doctor': 'x', 'starts_at': slot_at(self.doctor).isoformat()},
                            format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Appointment.objects.exists())

    def test_clinic_must_belong_to_doctor(self):
        other = make_clinic(self.city, 'Other Synthetic')
        with self.assertRaises(ValidationError):
            services.request_appointment(self.patient, self.patient, self.doctor, slot_at(self.doctor), clinic=other)

    def test_reason_length_and_not_accepting(self):
        with self.assertRaises(ValidationError):
            services.request_appointment(self.patient, self.patient, self.doctor, slot_at(self.doctor), reason='x' * 1001)
        Doctor.objects.filter(pk=self.doctor.pk).update(accepts_appointments=False)
        self.doctor.refresh_from_db()
        with self.assertRaises(services.DoctorsError):
            self.request()

    def test_valid_transitions_and_roles(self):
        a = self.request()
        with self.assertRaises(services.Forbidden):
            services.change_status(a, 'confirmed', self.patient, 'patient')             # patient cannot confirm
        with self.assertRaises(services.DoctorsError):
            services.change_status(a, 'completed', self.provider_user, 'provider')       # not from requested
        self.confirm(a)
        with self.assertRaises(services.DoctorsError):
            services.change_status(a, 'completed', self.provider_user, 'provider')       # not started yet
        with self.assertRaises(services.Forbidden):
            services.change_status(a, 'completed', self.patient, 'patient')
        services.change_status(a, 'completed', self.provider_user, 'provider', now=a.starts_at + datetime.timedelta(1))
        for target in ('cancelled', 'confirmed', 'requested', 'rejected'):
            with self.assertRaises(services.DoctorsError):
                services.change_status(a, target, self.provider_user, 'provider')
        b = self.request(when=slot_at(self.doctor, hour=11))
        services.change_status(b, 'rejected', self.provider_user, 'provider', note='Synthetic reason')
        with self.assertRaises(services.DoctorsError):
            self.confirm(b)
        history = list(a.events.values_list('to_status', 'actor_role'))
        self.assertEqual(history, [('requested', 'patient'), ('confirmed', 'provider'), ('completed', 'provider')])

    def test_conflicting_confirmations(self):
        when = slot_at(self.doctor)
        a = self.request(when=when)
        b = self.request(patient=self.stranger, when=when)
        self.confirm(a)
        with self.assertRaises(services.Conflict):
            self.confirm(b)
        self.assertEqual(Appointment.objects.filter(status='confirmed').count(), 1)
        r = self.api(self.provider_user).post(f'/api/v1/provider/appointments/{b.pk}/confirm/')
        self.assertEqual(r.status_code, 409)

    def test_overlapping_durations_conflict(self):
        a = self.request(when=slot_at(self.doctor, hour=10))
        self.confirm(a)
        Doctor.objects.filter(pk=self.doctor.pk).update(appointment_minutes=60)
        self.doctor.refresh_from_db()
        Appointment.objects.filter(pk=a.pk).update(ends_at=a.starts_at + datetime.timedelta(minutes=60))
        overlapping = Appointment.objects.create(patient=self.stranger, doctor=self.doctor,
                                                 starts_at=a.starts_at + datetime.timedelta(minutes=30),
                                                 ends_at=a.starts_at + datetime.timedelta(minutes=90),
                                                 created_by=self.stranger)
        with self.assertRaises(services.Conflict):
            self.confirm(overlapping)

    def test_database_constraint_is_last_line_of_defence(self):
        when = slot_at(self.doctor)
        Appointment.objects.create(patient=self.patient, doctor=self.doctor, starts_at=when,
                                   ends_at=when + datetime.timedelta(minutes=30), status='confirmed',
                                   created_by=self.patient)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Appointment.objects.create(patient=self.stranger, doctor=self.doctor, starts_at=when,
                                       ends_at=when + datetime.timedelta(minutes=30), status='confirmed',
                                       created_by=self.stranger)

    def test_concurrent_confirmation_integrity_path(self):
        """Simulates the race: both pass the overlap check; the unique index rejects the second."""
        when = slot_at(self.doctor)
        a = self.request(when=when)
        b = self.request(patient=self.stranger, when=when)
        Appointment.objects.filter(pk=a.pk).update(status='confirmed')               # "other worker" won
        with mock.patch.object(services.Appointment.objects, 'filter', wraps=services.Appointment.objects.filter) as f:
            def no_clash(*args, **kwargs):
                qs = Appointment.objects.all().filter(*args, **kwargs)
                return qs.none() if 'starts_at__lt' in kwargs else qs
            f.side_effect = no_clash
            with self.assertRaises(services.Conflict):
                self.confirm(b)
        b.refresh_from_db()
        self.assertEqual(b.status, 'requested')

    def test_stale_object_conflict(self):
        a = self.request()
        stale = Appointment.objects.get(pk=a.pk)
        services.change_status(a, 'cancelled', self.patient, 'patient')
        with self.assertRaises(services.DoctorsError):
            self.confirm(stale)
        self.assertEqual(Appointment.objects.get(pk=a.pk).status, 'cancelled')

    def test_duplicate_open_request(self):
        self.request()
        with self.assertRaises(services.Conflict):
            self.request()

    def test_request_rate_limit(self):
        for i in range(services.REQUEST_LIMIT):
            self.request(when=slot_at(self.doctor, days=2 + i))
        with self.assertRaises(services.RateLimited):
            self.request(when=slot_at(self.doctor, days=20))

    def test_patient_cancel_and_history_web(self):
        a = self.request()
        r = self.client.post(reverse('appointments:cancel', args=[a.pk]), {'note': 'Synthetic', '_profile': 'self'})
        self.assertRedirects(r, reverse('appointments:detail', args=[a.pk]))
        a.refresh_from_db()
        self.assertEqual(a.status, 'cancelled')
        self.assertContains(self.client.get(reverse('appointments:detail', args=[a.pk])), 'Cancelled')

    def test_api_create_list_detail_cancel(self):
        api = self.api()
        when = slot_at(self.doctor)
        r = api.post('/api/v1/appointments/', {'doctor': self.doctor.pk, 'starts_at': when.isoformat(),
                                               'clinic': self.clinic.pk, 'reason': 'Synthetic'}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        pk = r.json()['id']
        self.assertEqual(r.json()['history'][0]['to'], 'requested')
        self.assertEqual(api.get('/api/v1/appointments/').json()['count'], 1)
        self.assertEqual(api.get('/api/v1/appointments/?status=confirmed').json()['count'], 0)
        r = api.post(f'/api/v1/appointments/{pk}/cancel/')
        self.assertEqual(r.json()['status'], 'cancelled')
        self.assertEqual(api.post(f'/api/v1/appointments/{pk}/cancel/').status_code, 400)
        self.assertEqual(api.delete(f'/api/v1/appointments/{pk}/').status_code, 405)

    def test_idor_patient_and_provider(self):
        a = self.request()
        self.client.force_login(self.stranger)
        for name in ('detail',):
            self.assertEqual(self.client.get(reverse(f'appointments:{name}', args=[a.pk])).status_code, 404)
        for name in ('cancel', 'review', 'message'):
            r = self.client.post(reverse(f'appointments:{name}', args=[a.pk]), {'_profile': 'self'})
            self.assertEqual(r.status_code, 404, name)
        api = self.api(self.stranger)
        self.assertEqual(api.get(f'/api/v1/appointments/{a.pk}/').status_code, 404)
        self.assertEqual(api.post(f'/api/v1/appointments/{a.pk}/cancel/').status_code, 404)
        other_provider = make_user('provider2@example.test', self.city)
        make_doctor(self.clinic, name='Dr. Other Provider', user=other_provider, hours=False)
        self.assertEqual(self.api(other_provider).post(f'/api/v1/provider/appointments/{a.pk}/confirm/').status_code,
                         404)
        self.client.force_login(other_provider)
        self.assertEqual(self.client.post(reverse('provider:action', args=[a.pk, 'confirm'])).status_code, 404)
        a.refresh_from_db()
        self.assertEqual(a.status, 'requested')

    def test_patient_pages_render(self):
        a = self.request()
        for url in (reverse('appointments:list'), reverse('appointments:detail', args=[a.pk]),
                    reverse('appointments:conversations'),
                    reverse('appointments:new') + f'?doctor={self.doctor.pk}'):
            self.assertEqual(self.client.get(url).status_code, 200, url)


# ====================================================================== provider access & verification

class ProviderTests(Base):
    def test_ordinary_user_has_no_provider_access(self):
        for url in (reverse('provider:schedule'), reverse('provider:profile'), reverse('provider:conversations')):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertContains(self.client.get(reverse('provider:home')), 'Provider access')
        api = self.api()
        for url in ('/api/v1/provider/appointments/', '/api/v1/provider/conversations/', '/api/v1/provider/profile/',
                    '/api/v1/provider/profile/schedule/'):
            self.assertEqual(api.get(url).status_code, 404, url)

    def test_application_workflow(self):
        applicant = make_user('applicant@example.test', self.city)
        app = services.apply_as_provider(applicant, {'full_name': 'Dr. Applicant', 'licence_reference': 'LIC-1'})
        self.assertIsNone(services.provider_doctor(applicant))                         # applying grants nothing
        with self.assertRaises(services.DoctorsError):
            services.apply_as_provider(applicant, {'full_name': 'Again', 'licence_reference': 'LIC-1'})
        with self.assertRaises(services.Forbidden):
            services.approve_application(applicant, app)                              # not staff
        with self.assertRaises(services.Forbidden):
            services.approve_application(self.provider_user, app)
        services.approve_application(self.staff, app)
        doctor = services.provider_doctor(applicant)
        self.assertIsNotNone(doctor)
        self.assertEqual(doctor.verification_status, 'unverified')                   # approval ≠ verification
        self.assertEqual(doctor.source.code, 'manual-providers')
        self.assertEqual(ProviderApplication.objects.get().status, 'approved')
        with self.assertRaises(services.DoctorsError):
            services.approve_application(self.staff, app)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.PROVIDER).exists())

    def test_staff_cannot_approve_own_application(self):
        app = services.apply_as_provider(self.staff, {'full_name': 'Dr. Staff', 'licence_reference': 'LIC-2'})
        with self.assertRaises(services.Forbidden):
            services.approve_application(self.staff, app)
        services.reject_application(make_user('staff2@example.test', is_staff=True), app)
        self.assertEqual(ProviderApplication.objects.get().status, 'rejected')

    def test_web_and_api_application(self):
        r = self.client.post(reverse('provider:home'), {'full_name': 'Dr. Web', 'licence_reference': 'LIC-3'})
        self.assertRedirects(r, reverse('provider:home'))
        self.assertContains(self.client.get(reverse('provider:home')), 'Waiting for review')
        r = self.api(self.stranger).post('/api/v1/provider/profile/apply/', {'full_name': 'Dr. Api',
                                                                             'licence_reference': 'LIC-4'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.api(self.stranger).get('/api/v1/provider/profile/').status_code, 404)

    def test_family_profile_cannot_apply(self):
        child = add_child(self.patient)
        with self.assertRaises(services.Forbidden):
            services.apply_as_provider(child.profile_user, {'full_name': 'Kid', 'licence_reference': 'X'})
        self.assertIsNone(services.provider_doctor(child.profile_user))

    def test_verification_requires_documented_staff_process(self):
        with self.assertRaises(services.Forbidden):
            services.verify(self.provider_user, doctor=self.doctor, method='registry', reference='R')
        with self.assertRaises(ValidationError):
            services.verify(self.staff, doctor=self.doctor, method='registry', reference=' ')
        with self.assertRaises(ValidationError):
            services.verify(self.staff, doctor=self.doctor, method='gut-feeling', reference='R')
        record = services.verify(self.staff, doctor=self.doctor, method='registry', reference='REG-42')
        self.doctor.refresh_from_db()
        self.assertTrue(self.doctor.is_verified)
        self.assertEqual((record.verified_by, record.reference), (self.staff, 'REG-42'))
        self.assertContains(self.client.get(reverse('doctors:doctor', args=[self.doctor.pk])), 'Verified by MY HEALTH staff')
        services.revoke_verification(self.staff, doctor=self.doctor)
        self.doctor.refresh_from_db()
        self.assertFalse(self.doctor.is_verified)
        self.assertIsNotNone(VerificationRecord.objects.get().revoked_at)
        services.verify(self.staff, clinic=self.clinic, method='partner', reference='P-1')
        self.clinic.refresh_from_db()
        self.assertEqual(self.clinic.verification_status, 'verified')

    def test_staff_cannot_verify_own_profile(self):
        Doctor.objects.filter(pk=self.doctor.pk).update(user=self.staff)
        self.doctor.refresh_from_db()
        with self.assertRaises(services.Forbidden):
            services.verify(self.staff, doctor=self.doctor, method='registry', reference='R')

    def test_provider_cannot_self_verify_or_escalate(self):
        api = self.api(self.provider_user)
        for field, value in (('verification_status', 'verified'), ('user', self.stranger.pk), ('full_name', 'X'),
                             ('source', 1), ('is_active', False)):
            r = api.patch('/api/v1/provider/profile/update/', {field: value}, format='json')
            self.assertEqual(r.status_code, 400, field)
        self.assertNotIn('verification_status', ProviderProfileForm.base_fields)
        self.client.force_login(self.provider_user)
        self.client.post(reverse('provider:profile'), {'verification_status': 'verified', 'description': 'Synthetic',
                                                       'timezone': 'UTC', 'appointment_minutes': 30,
                                                       'accepts_appointments': 'on'})
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.verification_status, 'unverified')
        self.assertEqual(self.doctor.description, 'Synthetic')
        r = api.patch('/api/v1/provider/profile/update/', {'consultation_price': '-5'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = api.patch('/api/v1/provider/profile/update/', {'languages': ['ru', 'en']}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['languages'], ['ru', 'en'])

    def test_provider_dashboard_and_actions(self):
        a = self.request()
        self.client.force_login(self.provider_user)
        page = self.client.get(reverse('provider:home'))
        self.assertContains(page, 'Requests waiting for you')
        self.assertContains(page, self.patient.display_name)
        r = self.client.post(reverse('provider:action', args=[a.pk, 'confirm']))
        self.assertRedirects(r, reverse('provider:home'))
        a.refresh_from_db()
        self.assertEqual(a.status, 'confirmed')
        self.assertEqual(a.events.last().actor, self.provider_user)
        self.assertEqual(self.client.post(reverse('provider:action', args=[a.pk, 'explode'])).status_code, 404)
        for url in (reverse('provider:schedule'), reverse('provider:profile'), reverse('provider:conversations')):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get(reverse('appointments:detail', args=[a.pk])).status_code, 404)

    def test_provider_never_sees_other_medical_records(self):
        from apps.health.models import Measurement
        Measurement.objects.create(user=self.patient, kind='weight', value=Decimal('70.5'), measured_at=timezone.now())
        self.request()
        self.client.force_login(self.provider_user)
        page = self.client.get(reverse('provider:home')).content.decode()
        self.assertNotIn('70.5', page)
        body = self.api(self.provider_user).get('/api/v1/provider/appointments/').content.decode()
        self.assertIn('"patient_name"', body)
        self.assertNotIn('patient@example.test', body)
        self.assertNotIn('70.5', body)

    def test_provider_schedule_web_and_api(self):
        self.client.force_login(self.provider_user)
        r = self.client.post(reverse('provider:schedule'), {'do': 'hours', 'h-weekday': 0, 'h-start_time': '18:00',
                                                            'h-end_time': '17:00'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'The end must be after the start.')
        r = self.client.post(reverse('provider:schedule'), {'do': 'off', 't-start_date': '2027-02-01',
                                                            't-end_date': '2027-02-03', 't-note': 'Synthetic'})
        self.assertRedirects(r, reverse('provider:schedule'))
        api = self.api(self.provider_user)
        r = api.post('/api/v1/provider/profile/schedule/', {'type': 'hours', 'weekday': 9, 'start_time': '09:00',
                                                            'end_time': '10:00'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = api.post('/api/v1/provider/profile/schedule/', {'type': 'break', 'weekday': 1, 'start_time': 'noon',
                                                            'end_time': '10:00'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = api.post('/api/v1/provider/profile/schedule/', {'type': 'off', 'start_date': '2027-03-01',
                                                            'end_date': '2027-03-01'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        other = make_doctor(self.clinic, name='Dr. Not Mine', user=make_user('p3@example.test'))
        foreign = WorkingHours.objects.filter(doctor=other).first()
        r = api.delete('/api/v1/provider/profile/schedule/', {'type': 'hours', 'id': foreign.pk}, format='json')
        self.assertEqual(r.status_code, 404)
        self.assertTrue(WorkingHours.objects.filter(pk=foreign.pk).exists())
        r = self.client.post(reverse('provider:schedule'), {'do': 'del-hours', 'id': foreign.pk})
        self.assertEqual(r.status_code, 404)


# ====================================================================== reviews

class ReviewTests(Base):
    def test_only_after_completed_appointment(self):
        a = self.request()
        with self.assertRaises(services.DoctorsError):
            services.create_review(self.patient, self.patient, a, 5)
        self.confirm(a)
        with self.assertRaises(services.DoctorsError):
            services.create_review(self.patient, self.patient, a, 5)
        self.assertIsNone(self.client.get(reverse('appointments:detail', args=[a.pk])).context['review_form'])
        services.change_status(a, 'completed', self.provider_user, 'provider', now=a.ends_at)
        self.assertIsNotNone(self.client.get(reverse('appointments:detail', args=[a.pk])).context['review_form'])
        r = self.client.post(reverse('appointments:review', args=[a.pk]), {'rating': 4, 'comment': 'Synthetic',
                                                                          '_profile': 'self'})
        self.assertRedirects(r, reverse('appointments:detail', args=[a.pk]))
        self.assertEqual(Review.objects.get().rating, 4)

    def test_no_duplicates_and_validation(self):
        a = self.completed()
        for rating in (0, 6, 'x', None):
            with self.assertRaises(ValidationError):
                services.create_review(self.patient, self.patient, a, rating)
        with self.assertRaises(ValidationError):
            services.create_review(self.patient, self.patient, a, 5, 'x' * 2001)
        services.create_review(self.patient, self.patient, a, 5)
        with self.assertRaises(services.Conflict):
            services.create_review(self.patient, self.patient, a, 1)
        self.assertEqual(self.api().post(f'/api/v1/appointments/{a.pk}/review/', {'rating': 2}, format='json')
                         .status_code, 400)
        with self.assertRaises(services.Forbidden):
            services.create_review(self.stranger, self.stranger, a, 1)

    def test_rating_from_published_reviews_only(self):
        second_clinic = make_clinic(self.city, 'Second Synthetic')
        self.doctor.clinics.add(second_clinic)                                       # joins must not skew the average
        reviews = []
        for i, rating in enumerate((5, 4, 1)):
            patient = make_user(f'r{i}@example.test', self.city)
            a = self.request(patient=patient, when=slot_at(self.doctor, hour=10 + i))
            self.confirm(a)
            services.change_status(a, 'completed', self.provider_user, 'provider', now=a.ends_at)
            reviews.append(services.create_review(patient, patient, a, rating))
        doctors, _ = services.search_doctors(self.city)
        self.assertAlmostEqual(float(doctors[0].rating), 10 / 3, places=3)
        self.assertEqual(doctors[0].review_count, 3)
        services.report_review(self.stranger, reviews[2], 'Synthetic: looks fake')
        doctors, _ = services.search_doctors(self.city)
        self.assertAlmostEqual(float(doctors[0].rating), 4.5)
        self.assertEqual(doctors[0].review_count, 2)
        data = self.api().get(f'/api/v1/doctors/{self.doctor.pk}/').json()
        self.assertEqual((data['rating'], data['review_count']), (4.5, 2))

    def test_report_and_moderation(self):
        a = self.completed()
        review = services.create_review(self.patient, self.patient, a, 2, 'Synthetic')
        r = self.api(self.stranger).post(f'/api/v1/reviews/{review.pk}/report/', {'reason': ''}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.api(self.stranger).post(f'/api/v1/reviews/{review.pk}/report/', {'reason': 'Synthetic'}, format='json')
        self.assertEqual(r.status_code, 200)
        review.refresh_from_db()
        self.assertEqual(review.status, 'hidden')
        self.assertNotContains(self.client.get(reverse('doctors:doctor', args=[self.doctor.pk])), 'Synthetic</p>')
        self.assertEqual(self.api(self.stranger).post(f'/api/v1/reviews/{review.pk}/report/', {'reason': 'Again'},
                                                      format='json').status_code, 404)
        with self.assertRaises(services.Forbidden):
            services.moderate_review(self.stranger, review, True)
        services.moderate_review(self.staff, review, True)
        review.refresh_from_db()
        self.assertEqual(review.status, 'published')
        with self.assertRaises(services.Conflict):
            services.report_review(self.stranger, review, 'Once more')
        self.assertEqual(ReviewReport.objects.count(), 1)

    def test_review_comment_escaped(self):
        a = self.completed()
        services.create_review(self.patient, self.patient, a, 3, '<img src=x onerror=alert(1)>')
        page = self.client.get(reverse('doctors:doctor', args=[self.doctor.pk])).content.decode()
        self.assertNotIn('<img src=x', page)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', page)


# ====================================================================== messaging

class MessagingTests(Base):
    def setUp(self):
        super().setUp()
        self.appointment = self.request()
        self.conversation = services.start_conversation(self.patient, self.patient, self.appointment)

    def test_start_requires_own_appointment_and_messaging_doctor(self):
        with self.assertRaises(services.Forbidden):
            services.start_conversation(self.stranger, self.stranger, self.appointment)
        again = services.start_conversation(self.patient, self.patient, self.appointment)
        self.assertEqual(again.pk, self.conversation.pk)                            # one open conversation per pair
        quiet = make_doctor(self.clinic, name='Dr. Quiet', user=make_user('q@example.test'), accepts_messages=False)
        a = self.request(doctor=quiet)
        with self.assertRaises(services.DoctorsError):
            services.start_conversation(self.patient, self.patient, a)
        no_account = make_doctor(self.clinic, name='Dr. No Account')
        with self.assertRaises(services.DoctorsError):
            services.start_conversation(self.patient, self.patient, self.request(doctor=no_account))
        b = self.request(when=slot_at(self.doctor, hour=11))
        services.change_status(b, 'rejected', self.provider_user, 'provider')
        Conversation.objects.all().delete()
        with self.assertRaises(services.DoctorsError):
            services.start_conversation(self.patient, self.patient, b)

    def test_send_read_unread_and_close(self):
        services.send_message(self.conversation, self.patient, 'patient', 'Synthetic question')
        self.assertEqual(services.unread(self.conversation, 'provider'), 1)
        self.client.force_login(self.provider_user)
        page = self.client.get(reverse('provider:conversation', args=[self.conversation.pk]))
        self.assertContains(page, 'Synthetic question')
        self.assertContains(page, 'Not for emergencies.')
        self.conversation.refresh_from_db()
        self.assertEqual(services.unread(self.conversation, 'provider'), 0)
        r = self.client.post(reverse('provider:conversation', args=[self.conversation.pk]),
                             {'do': 'send', 'body': 'Synthetic answer'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Message.objects.last().sender_role, 'provider')
        self.conversation.refresh_from_db()
        self.assertEqual(services.unread(self.conversation, 'patient'), 1)
        api = self.api()
        data = api.get(f'/api/v1/conversations/{self.conversation.pk}/').json()
        self.assertEqual([m['body'] for m in data['messages']], ['Synthetic question', 'Synthetic answer'])
        self.assertIn('emergency', data['note'])
        self.assertEqual(api.get('/api/v1/conversations/').json()['results'][0]['unread'], 0)
        r = api.post(f'/api/v1/conversations/{self.conversation.pk}/close/')
        self.assertTrue(r.json()['closed'])
        r = api.post(f'/api/v1/conversations/{self.conversation.pk}/messages/', {'body': 'Late'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_validation_and_rate_limit(self):
        for body in ('', '   ', 'x' * (Message.MAX_LENGTH + 1)):
            with self.assertRaises(ValidationError):
                services.send_message(self.conversation, self.patient, 'patient', body)
        for i in range(services.MESSAGE_LIMIT):
            services.send_message(self.conversation, self.patient, 'patient', f'Synthetic {i}')
        with self.assertRaises(services.RateLimited):
            services.send_message(self.conversation, self.patient, 'patient', 'One too many')

    def test_only_participants(self):
        c = self.conversation
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(reverse('appointments:conversation', args=[c.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('appointments:conversation', args=[c.pk]),
                                          {'body': 'Intrusion', '_profile': 'self'}).status_code, 404)
        self.assertEqual(self.client.get(reverse('provider:conversation', args=[c.pk])).status_code, 404)
        api = self.api(self.stranger)
        self.assertEqual(api.get(f'/api/v1/conversations/{c.pk}/').status_code, 404)
        self.assertEqual(api.post(f'/api/v1/conversations/{c.pk}/messages/', {'body': 'x'}, format='json').status_code,
                         404)
        other_provider = make_user('p2@example.test')
        make_doctor(self.clinic, name='Dr. Other', user=other_provider, hours=False)
        self.assertEqual(self.api(other_provider).get(f'/api/v1/provider/conversations/{c.pk}/').status_code, 404)
        self.assertEqual(api.get('/api/v1/conversations/').json()['count'], 0)
        self.assertFalse(Message.objects.filter(body='Intrusion').exists())

    def test_no_message_content_in_logs_and_escaped(self):
        with mock.patch('logging.Logger._log') as info:
            services.send_message(self.conversation, self.patient, 'patient', 'SECRET-SYNTHETIC <b>bold</b>')
        self.assertNotIn('SECRET-SYNTHETIC', str(info.call_args_list))
        for log in AuditLog.objects.all():
            self.assertNotIn('SECRET-SYNTHETIC', str(log.metadata))
        page = self.client.get(reverse('appointments:conversation', args=[self.conversation.pk])).content.decode()
        self.assertIn('SECRET-SYNTHETIC &lt;b&gt;bold&lt;/b&gt;', page)
        self.assertIn('Not for emergencies.', page)

    def test_demo_doctor_cannot_be_messaged(self):
        demo.load_city(self.city)
        d = Doctor.objects.filter(source__code='demo-providers', accepts_appointments=True).first()
        a = self.request(doctor=d, when=scheduling.day_slots(d, slot_at(d, weekday_only=True).date())[0].starts_at)
        r = self.api().post(f'/api/v1/appointments/{a.pk}/conversation/')
        self.assertEqual(r.status_code, 400)

    def test_web_chat_flow(self):
        r = self.client.post(reverse('appointments:message', args=[self.appointment.pk]), {'_profile': 'self'})
        self.assertRedirects(r, reverse('appointments:conversation', args=[self.conversation.pk]))
        r = self.client.post(reverse('appointments:conversation', args=[self.conversation.pk]),
                             {'do': 'send', 'body': 'Hello synthetic', '_profile': 'self'})
        self.assertEqual(r.status_code, 302)
        self.assertContains(self.client.get(reverse('appointments:conversations')), 'Dr. Synthetic One')
        self.client.post(reverse('appointments:conversation', args=[self.conversation.pk]),
                         {'do': 'close', '_profile': 'self'})
        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.status, 'closed')
        self.assertEqual(self.conversation.closed_by, self.patient)


# ====================================================================== family integration

class FamilyIntegrationTests(Base):
    def setUp(self):
        super().setUp()
        self.child = add_child(self.patient)
        self.caregiver = make_user('caregiver@example.test', self.city)
        self.viewer = make_user('viewer@example.test', self.city)
        self.caregiver_access = share(self.patient, self.child, self.caregiver, 'caregiver')
        self.viewer_access = share(self.patient, self.child, self.viewer, 'viewer')

    def switch(self, client, member):
        client.post(reverse('family:switch'), {'profile': member.pk if member else 'self', 'next': '/app/'})

    def post_request(self, client, member, when=None):
        when = when or slot_at(self.doctor)
        return client.post(reverse('appointments:new'), {'doctor': self.doctor.pk, 'starts_at': when.isoformat(),
                                                         'kind': 'consultation', '_profile': member.pk if member else 'self'})

    def test_registered_in_medical_namespaces(self):
        self.assertIn('appointments', family_services.MEDICAL_NAMESPACES)
        self.assertIn('appointments_api', family_services.MEDICAL_NAMESPACES)
        self.assertNotIn('doctors', family_services.MEDICAL_NAMESPACES)               # directory acts as the account
        self.assertNotIn('provider', family_services.MEDICAL_NAMESPACES)
        self.assertNotIn('provider_api', family_services.MEDICAL_NAMESPACES)
        self.assertTrue(family_services.can_write('caregiver', 'appointments'))
        self.assertTrue(family_services.can_write('caregiver', 'appointments_api'))
        self.assertFalse(family_services.can_write('viewer', 'appointments'))

    def test_caregiver_requests_for_child_with_actor_recorded(self):
        client = Client()
        client.force_login(self.caregiver)
        self.switch(client, self.child)
        r = self.post_request(client, self.child)
        self.assertEqual(r.status_code, 302)
        a = Appointment.objects.get()
        self.assertEqual((a.patient, a.created_by), (self.child.profile_user, self.caregiver))
        self.assertEqual(a.events.get().actor, self.caregiver)
        log = AuditLog.objects.filter(action=AuditLog.Action.APPOINTMENT).last()
        self.assertEqual((log.user, log.actor), (self.child.profile_user, self.caregiver))
        page = client.get(reverse('appointments:list'))
        self.assertContains(page, 'Dr. Synthetic One')
        self.assertContains(page, 'Kid Synthetic')
        self.switch(client, None)
        self.assertNotContains(client.get(reverse('appointments:list')), 'Dr. Synthetic One')   # own profile is empty

    def test_viewer_reads_but_cannot_write(self):
        a = self.request(patient=self.child.profile_user, actor=self.patient)
        client = Client()
        client.force_login(self.viewer)
        self.switch(client, self.child)
        self.assertContains(client.get(reverse('appointments:detail', args=[a.pk])), 'Dr. Synthetic One')
        self.assertEqual(self.post_request(client, self.child, slot_at(self.doctor, hour=11)).status_code, 403)
        r = client.post(reverse('appointments:cancel', args=[a.pk]), {'_profile': self.child.pk})
        self.assertEqual(r.status_code, 403)
        api = self.api(self.viewer)
        self.assertEqual(api.get('/api/v1/appointments/', HTTP_X_PROFILE_ID=str(self.child.pk)).json()['count'], 1)
        r = api.post(f'/api/v1/appointments/{a.pk}/cancel/', HTTP_X_PROFILE_ID=str(self.child.pk))
        self.assertEqual(r.status_code, 403)
        a.refresh_from_db()
        self.assertEqual(a.status, 'requested')

    def test_revocation_is_immediate(self):
        api = self.api(self.caregiver)
        self.assertEqual(api.get('/api/v1/appointments/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 200)
        family_services.revoke_access(self.patient, self.caregiver_access)
        self.assertEqual(api.get('/api/v1/appointments/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)
        r = api.post('/api/v1/appointments/', {'doctor': self.doctor.pk, 'starts_at': slot_at(self.doctor).isoformat()},
                     format='json', HTTP_X_PROFILE_ID=str(self.child.pk))
        self.assertEqual(r.status_code, 404)
        client = Client()
        client.force_login(self.caregiver)
        session = client.session
        session['family_profile_id'] = self.child.pk
        session.save()
        self.assertEqual(self.post_request(client, self.child).status_code, 403)
        self.assertFalse(Appointment.objects.exists())

    def test_unauthorized_switching_and_stale_forms(self):
        api = self.api(self.stranger)
        self.assertEqual(api.get('/api/v1/appointments/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)
        self.assertEqual(api.get('/api/v1/conversations/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)
        client = Client()
        client.force_login(self.caregiver)
        self.switch(client, self.child)
        self.assertEqual(self.post_request(client, None).status_code, 409)           # form shown for "self"
        self.switch(client, None)
        self.assertEqual(self.post_request(client, self.child).status_code, 409)     # form shown for the child
        self.assertFalse(Appointment.objects.exists())

    def test_profile_records_isolated(self):
        own = self.request()
        kid = self.request(patient=self.child.profile_user, actor=self.patient, when=slot_at(self.doctor, hour=11))
        api = self.api()
        self.assertEqual([a['id'] for a in api.get('/api/v1/appointments/').json()['results']], [own.pk])
        self.assertEqual([a['id'] for a in api.get('/api/v1/appointments/', HTTP_X_PROFILE_ID=str(self.child.pk))
                          .json()['results']], [kid.pk])
        self.assertEqual(api.get(f'/api/v1/appointments/{kid.pk}/').status_code, 404)  # not in the own profile

    def test_provider_gets_only_the_appointment_profile(self):
        kid = self.request(patient=self.child.profile_user, actor=self.patient)
        from apps.health.models import Measurement
        Measurement.objects.create(user=self.child.profile_user, kind='weight', value=Decimal('21.5'),
                                   measured_at=timezone.now())
        api = self.api(self.provider_user)
        data = api.get('/api/v1/provider/appointments/').json()
        self.assertEqual([r['id'] for r in data['results']], [kid.pk])
        self.assertEqual(data['results'][0]['patient_name'], self.child.profile_user.display_name)
        body = api.get(f'/api/v1/provider/appointments/{kid.pk}/').content.decode()
        self.assertNotIn('patient@example.test', body)                              # never the family account
        self.assertNotIn('21.5', body)
        self.assertEqual(api.get('/api/v1/appointments/', HTTP_X_PROFILE_ID=str(self.child.pk)).status_code, 404)

    def test_family_summary_shows_upcoming_appointment(self):
        self.request(patient=self.child.profile_user, actor=self.patient)
        summary = family_services.profile_summary(self.child.profile_user)
        self.assertEqual(len(summary['appointments']), 1)
        page = self.client.get(reverse('family:member', args=[self.child.pk]))
        self.assertContains(page, 'requested, not confirmed')


# ====================================================================== CSRF, audit, migrations

class SecurityTests(Base):
    def test_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.patient)
        r = client.post(reverse('appointments:new'), {'doctor': self.doctor.pk, 'starts_at': slot_at(self.doctor)
                                                      .isoformat(), 'kind': 'consultation', '_profile': 'self'})
        self.assertEqual(r.status_code, 403)
        api = APIClient(enforce_csrf_checks=True)
        api.login(email='patient@example.test', password=PASSWORD)
        r = api.post('/api/v1/appointments/', {'doctor': self.doctor.pk, 'starts_at': slot_at(self.doctor).isoformat()},
                     format='json')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Appointment.objects.exists())

    def test_audit_has_no_sensitive_text(self):
        a = services.request_appointment(self.patient, self.patient, self.doctor, slot_at(self.doctor),
                                         reason='SENSITIVE-REASON')
        c = services.start_conversation(self.patient, self.patient, a)
        services.send_message(c, self.patient, 'patient', 'SENSITIVE-BODY')
        self.confirm(a)
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertTrue({AuditLog.Action.APPOINTMENT, AuditLog.Action.CONVERSATION} <= actions)
        for log in AuditLog.objects.all():
            self.assertNotIn('SENSITIVE', str(log.metadata))

    def test_migrations_consistent(self):
        out = StringIO()
        call_command('makemigrations', '--check', '--dry-run', stdout=out, stderr=out)
        self.assertIn('No changes detected', out.getvalue())
        self.assertTrue(DataSource.objects.filter(code='demo-providers', kind='demo').exists())
        self.assertTrue(DataSource.objects.filter(code='manual-providers', kind='manual').exists())
