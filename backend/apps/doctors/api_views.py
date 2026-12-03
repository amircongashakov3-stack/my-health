"""Doctors & Clinics API. Session auth + CSRF; PUT not allowed; others' objects → 404.

* Directory endpoints (namespace ``doctors_api``) contain no patient data;
  reviews are anonymous.
* Patient endpoints (``appointments_api`` — a MEDICAL namespace): send
  ``X-Profile-Id`` to act for a family member (Family Health rules apply).
* Provider endpoints (``provider_api``): only an account approved by staff.
"""

import datetime

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.paginator import Paginator
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.accounts.models import City

from . import scheduling, services
from .forms import DoctorSearchForm
from .models import (Appointment, Clinic, Conversation, Doctor, Review, ScheduleBreak, Specialty, TimeOff,
                     WorkingHours)
from django.utils.translation import gettext

PAGE = 20


def _account(request):
    account = getattr(request._request, 'account', None)
    return account if account is not None and getattr(account, 'is_authenticated', False) else request.user


def _page(request, items, fn):
    paginator = Paginator(items, PAGE)
    try:
        number = int(request.query_params.get('page', 1))
    except ValueError:
        raise ValidationError({'page': gettext('Must be a number.')})
    if number < 1 or (number > paginator.num_pages and paginator.count):
        raise NotFound(gettext('No such page.'))
    page = paginator.get_page(number)
    return Response({'count': paginator.count, 'page': page.number, 'pages': paginator.num_pages,
                     'results': [fn(x) for x in page.object_list]})


def _err(exc):
    if isinstance(exc, DjangoValidationError):
        return ValidationError(getattr(exc, 'message_dict', {'detail': exc.messages}))
    return ValidationError({'detail': str(exc)})


def source_data(source):
    return {'code': source.code, 'kind': source.kind, 'is_demo': source.is_demo,
            'label': services.source_label(source), 'attribution': source.attribution}


def doctor_data(d, full=False):
    data = {'id': d.pk, 'full_name': d.full_name, 'specialties': [s.code for s in d.specialties.all()],
            'languages': d.languages, 'experience_years': d.experience_years,
            'consultation_price': str(d.consultation_price) if d.consultation_price is not None else None,
            'currency': d.currency or None, 'verified': d.is_verified, 'is_demo': d.is_demo,
            'rating': round(float(d.rating), 2) if getattr(d, 'rating', None) is not None else None,
            'review_count': getattr(d, 'review_count', None), 'accepts_appointments': d.accepts_appointments,
            'accepts_messages': services.can_message(d), 'has_photo': bool(d.photo),
            'clinics': [c.pk for c in d.clinics.all()], 'source': source_data(d.source)}
    if full:
        data.update({'qualifications': d.qualifications, 'description': d.description, 'timezone': d.timezone,
                     'appointment_minutes': d.appointment_minutes})
    return data


def clinic_data(c):
    return {'id': c.pk, 'name': c.name, 'kind': c.kind, 'description': c.description, 'city': c.city.name,
            'country': c.country.code, 'address': c.address,
            'latitude': float(c.latitude) if c.latitude is not None else None,
            'longitude': float(c.longitude) if c.longitude is not None else None,
            'phone': c.phone or None, 'website': c.website or None, 'opening_hours': c.opening_hours or None,
            'specialties': [s.code for s in c.specialties.all()], 'services': c.services,
            'verified': c.verification_status == 'verified', 'is_demo': c.is_demo,
            'rating': round(float(c.rating), 2) if getattr(c, 'rating', None) is not None else None,
            'review_count': getattr(c, 'review_count', None), 'data_updated_at': c.data_updated_at,
            'source': source_data(c.source)}


def review_data(r):
    """Anonymous: no patient name or account is ever returned."""
    return {'id': r.pk, 'rating': r.rating, 'comment': r.comment, 'created_at': r.created_at}


def _city(request):
    raw = request.query_params.get('city')
    if raw:
        if not raw.isdigit():
            raise ValidationError({'city': gettext('Must be a city id.')})
        city = City.objects.select_related('country').filter(pk=int(raw)).first()
        if city is None:
            raise ValidationError({'city': gettext('Unknown city.')})
        return city
    city = _account(request).city
    if city is None:
        raise ValidationError({'city': gettext('Choose your city in your profile or pass ?city=<id>.')})
    return city


# ================================================================ directory

class SpecialtyViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        return Response({'results': [{'code': s.code, 'name': s.name} for s in services.specialties()]})


class DoctorViewSet(viewsets.ViewSet):
    """doctors/?q=&specialty=&city=&language=&max_price=&verified=1&sort=name|price|price_desc|rating&page="""

    permission_classes = [permissions.IsAuthenticated]

    def _get(self, pk):
        doctor = services.with_ratings(Doctor.objects.filter(is_active=True)).filter(pk=pk).first()
        if doctor is None:
            raise NotFound()
        return doctor

    def list(self, request):
        params = request.query_params.copy()
        specialty_code = params.pop('specialty', [''])[0]
        form = DoctorSearchForm({k: v for k, v in params.items() if k in ('q', 'language', 'max_price', 'sort')})
        if not form.is_valid():
            raise ValidationError(form.errors)
        specialty = None
        if specialty_code:
            specialty = Specialty.objects.filter(code=specialty_code, is_active=True).first()
            if specialty is None:
                raise ValidationError({'specialty': gettext('Unknown specialty code.')})
        verified = request.query_params.get('verified')
        if verified not in (None, '', '0', '1'):
            raise ValidationError({'verified': gettext('Use 1 or 0.')})
        city = _city(request)
        doctors, currency = services.search_doctors(
            city, q=form.cleaned_data.get('q', ''), specialty=specialty, language=form.cleaned_data.get('language', ''),
            max_price=form.cleaned_data.get('max_price'), verified=True if verified == '1' else None,
            sort=form.cleaned_data.get('sort') or 'name')
        response = _page(request, doctors, doctor_data)
        response.data.update({'city': city.name, 'price_currency': currency,
                              'note': gettext('Unknown prices, ratings and availability are null — never estimated.')})
        return response

    def retrieve(self, request, pk=None):
        return Response(doctor_data(self._get(pk), full=True))

    @action(detail=True, methods=['get'])
    def availability(self, request, pk=None):
        doctor = self._get(pk)
        day = parse_date(request.query_params.get('date', '') or '') or timezone.now().astimezone(doctor.tz).date()
        slots = scheduling.day_slots(doctor, day)
        return Response({'doctor': doctor.pk, 'date': day, 'timezone': doctor.timezone,
                         'has_schedule': doctor.working_hours.exists(), 'is_demo': doctor.is_demo,
                         'slots': [{'starts_at': s.starts_at, 'ends_at': s.ends_at, 'clinic': s.clinic_id} for s in slots]})

    @action(detail=True, methods=['get'])
    def reviews(self, request, pk=None):
        doctor = self._get(pk)
        return _page(request, list(doctor.reviews.filter(status=Review.Status.PUBLISHED)), review_data)


class ClinicViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        kind = request.query_params.get('kind', '')
        if kind and kind not in Clinic.Kind.values:
            raise ValidationError({'kind': gettext('Unknown clinic type.')})
        q = request.query_params.get('q', '')
        if len(q) > 80:
            raise ValidationError({'q': gettext('At most 80 characters.')})
        clinics = services.search_clinics(_city(request), q=q, kind=kind)
        return _page(request, clinics, clinic_data)

    def retrieve(self, request, pk=None):
        clinic = services.with_ratings(Clinic.objects.filter(is_active=True)).filter(pk=pk).first()
        if clinic is None:
            raise NotFound()
        return Response({**clinic_data(clinic), 'doctors': [d.pk for d in clinic.doctors.filter(is_active=True)]})

    @action(detail=True, methods=['get'])
    def reviews(self, request, pk=None):
        clinic = Clinic.objects.filter(pk=pk, is_active=True).first()
        if clinic is None:
            raise NotFound()
        return _page(request, list(clinic.reviews.filter(status=Review.Status.PUBLISHED)), review_data)


class ReviewViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]

    @action(detail=True, methods=['post'])
    def report(self, request, pk=None):
        review = Review.objects.filter(pk=pk, status=Review.Status.PUBLISHED).first()
        if review is None:
            raise NotFound()
        try:
            services.report_review(_account(request), review, request.data.get('reason', ''), request=request._request)
        except (services.DoctorsError, DjangoValidationError) as exc:
            raise _err(exc)
        return Response({'reported': True})


# ================================================================ patient (medical namespace)

def appointment_data(a, events=False):
    data = {'id': a.pk, 'doctor': {'id': a.doctor_id, 'full_name': a.doctor.full_name, 'is_demo': a.doctor.is_demo},
            'clinic': a.clinic_id, 'starts_at': a.starts_at, 'ends_at': a.ends_at, 'kind': a.kind, 'reason': a.reason,
            'status': a.status, 'confirmed': a.status == Appointment.Status.CONFIRMED,
            'is_simulated': a.is_simulated, 'created_at': a.created_at, 'updated_at': a.updated_at}
    if events:
        data['history'] = [{'from': e.from_status or None, 'to': e.to_status, 'by': e.actor_role,
                            'at': e.created_at, 'note': e.note or None} for e in a.events.all()]
    return data


def conversation_data(c, side):
    return {'id': c.pk, 'doctor': {'id': c.doctor_id, 'full_name': c.doctor.full_name},
            'status': c.status, 'last_message_at': c.last_message_at, 'unread': services.unread(c, side),
            'note': services.EMERGENCY_NOTE}


def message_data(m):
    return {'id': m.pk, 'sender_role': m.sender_role, 'body': m.body, 'created_at': m.created_at}


class AppointmentViewSet(viewsets.ViewSet):
    """appointments/ GET, POST {doctor, starts_at, clinic?, kind?, reason?} · {id}/ · {id}/cancel/ ·
    {id}/review/ {rating, comment} · {id}/conversation/ (start)"""

    permission_classes = [permissions.IsAuthenticated]

    def _own(self, request, pk):
        a = Appointment.objects.select_related('doctor__source').filter(pk=pk, patient=request.user).first()
        if a is None:
            raise NotFound()
        return a

    def list(self, request):
        qs = Appointment.objects.filter(patient=request.user).select_related('doctor__source').order_by('-starts_at')
        wanted = request.query_params.get('status')
        if wanted:
            if wanted not in Appointment.Status.values:
                raise ValidationError({'status': gettext('Unknown status.')})
            qs = qs.filter(status=wanted)
        return _page(request, list(qs), appointment_data)

    def retrieve(self, request, pk=None):
        return Response(appointment_data(self._own(request, pk), events=True))

    def create(self, request):
        doctor = Doctor.objects.filter(pk=request.data.get('doctor') if isinstance(request.data.get('doctor'), int) else 0,
                                       is_active=True).first()
        if doctor is None:
            raise ValidationError({'doctor': gettext('Unknown doctor.')})
        starts_at = parse_datetime(str(request.data.get('starts_at') or ''))
        if starts_at is None or timezone.is_naive(starts_at):
            raise ValidationError({'starts_at': gettext('Give an ISO date-time with a time zone.')})
        clinic = None
        if request.data.get('clinic') is not None:
            clinic = Clinic.objects.filter(pk=request.data.get('clinic') if isinstance(request.data.get('clinic'), int)
                                           else 0).first()
            if clinic is None:
                raise ValidationError({'clinic': gettext('Unknown clinic.')})
        try:
            a = services.request_appointment(request.user, _account(request), doctor, starts_at, clinic=clinic,
                                             kind=request.data.get('kind') or Appointment.Kind.CONSULTATION,
                                             reason=str(request.data.get('reason') or ''), request=request._request)
        except (services.DoctorsError, DjangoValidationError) as exc:
            raise _err(exc)
        return Response(appointment_data(a, events=True), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        a = self._own(request, pk)
        try:
            services.change_status(a, Appointment.Status.CANCELLED, _account(request), 'patient',
                                   note=str(request.data.get('note') or ''), request=request._request)
        except services.DoctorsError as exc:
            raise _err(exc)
        return Response(appointment_data(self._own(request, pk), events=True))

    @action(detail=True, methods=['post'])
    def review(self, request, pk=None):
        a = self._own(request, pk)
        try:
            r = services.create_review(request.user, _account(request), a, request.data.get('rating'),
                                       str(request.data.get('comment') or ''), request=request._request)
        except (services.DoctorsError, DjangoValidationError) as exc:
            raise _err(exc)
        return Response(review_data(r), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def conversation(self, request, pk=None):
        a = self._own(request, pk)
        try:
            c = services.start_conversation(request.user, _account(request), a, request=request._request)
        except services.DoctorsError as exc:
            raise _err(exc)
        return Response(conversation_data(c, 'patient'), status=status.HTTP_201_CREATED)


class _ChatMixin:
    side = 'patient'

    def _messages(self, request, c):
        services.mark_read(c, self.side)
        return {**conversation_data(c, self.side), 'messages': [message_data(m) for m in c.messages.all()]}

    def _send(self, request, c):
        try:
            m = services.send_message(c, _account(request), self.side, str(request.data.get('body') or ''),
                                      request=request._request)
        except (services.DoctorsError, DjangoValidationError) as exc:
            raise _err(exc)
        return Response(message_data(m), status=status.HTTP_201_CREATED)


class ConversationViewSet(_ChatMixin, viewsets.ViewSet):
    """conversations/ · {id}/ (messages) · {id}/messages/ POST {body} · {id}/close/"""

    permission_classes = [permissions.IsAuthenticated]

    def _own(self, request, pk):
        c = Conversation.objects.select_related('doctor').filter(pk=pk, patient=request.user).first()
        if c is None:
            raise NotFound()
        return c

    def list(self, request):
        items = list(Conversation.objects.filter(patient=request.user).select_related('doctor'))
        return _page(request, items, lambda c: conversation_data(c, 'patient'))

    def retrieve(self, request, pk=None):
        return Response(self._messages(request, self._own(request, pk)))

    @action(detail=True, methods=['post'])
    def messages(self, request, pk=None):
        return self._send(request, self._own(request, pk))

    @action(detail=True, methods=['post'])
    def close(self, request, pk=None):
        c = self._own(request, pk)
        services.close_conversation(c, _account(request), 'patient', request=request._request)
        return Response({'closed': True})


# ================================================================ provider

def _provider(request):
    doctor = services.provider_doctor(_account(request))
    if doctor is None:
        raise NotFound(gettext('This is not an approved provider account.'))
    return doctor


def provider_appointment_data(a):
    """Only what the provider needs for THIS appointment — the patient's name,
    never other medical records or the family account."""
    return {**appointment_data(a, events=True), 'patient_name': a.patient.display_name}


class ProviderAppointmentViewSet(viewsets.ViewSet):
    """provider/appointments/?status= · {id}/confirm|reject|complete|cancel/"""

    permission_classes = [permissions.IsAuthenticated]

    def _own(self, request, pk):
        a = Appointment.objects.select_related('doctor__source', 'patient').filter(pk=pk, doctor=_provider(request)).first()
        if a is None:
            raise NotFound()
        return a

    def list(self, request):
        qs = _provider(request).appointments.select_related('doctor__source', 'patient').order_by('starts_at')
        wanted = request.query_params.get('status')
        if wanted:
            if wanted not in Appointment.Status.values:
                raise ValidationError({'status': gettext('Unknown status.')})
            qs = qs.filter(status=wanted)
        return _page(request, list(qs), provider_appointment_data)

    def retrieve(self, request, pk=None):
        return Response(provider_appointment_data(self._own(request, pk)))

    def _change(self, request, pk, target):
        a = self._own(request, pk)
        try:
            services.change_status(a, target, _account(request), 'provider', note=str(request.data.get('note') or ''),
                                   request=request._request)
        except services.Conflict as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except services.DoctorsError as exc:
            raise _err(exc)
        return Response(provider_appointment_data(self._own(request, pk)))

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        return self._change(request, pk, Appointment.Status.CONFIRMED)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        return self._change(request, pk, Appointment.Status.REJECTED)

    @action(detail=True, methods=['post'])
    def complete(self, request, pk=None):
        return self._change(request, pk, Appointment.Status.COMPLETED)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        return self._change(request, pk, Appointment.Status.CANCELLED)


class ProviderConversationViewSet(_ChatMixin, viewsets.ViewSet):
    side = 'provider'
    permission_classes = [permissions.IsAuthenticated]

    def _own(self, request, pk):
        c = Conversation.objects.select_related('doctor').filter(pk=pk, doctor=_provider(request)).first()
        if c is None:
            raise NotFound()
        return c

    def list(self, request):
        items = list(_provider(request).conversations.select_related('doctor'))
        return _page(request, items, lambda c: conversation_data(c, 'provider'))

    def retrieve(self, request, pk=None):
        return Response(self._messages(request, self._own(request, pk)))

    @action(detail=True, methods=['post'])
    def messages(self, request, pk=None):
        return self._send(request, self._own(request, pk))

    @action(detail=True, methods=['post'])
    def close(self, request, pk=None):
        c = self._own(request, pk)
        services.close_conversation(c, _account(request), 'provider', request=request._request)
        return Response({'closed': True})


class ProviderProfileViewSet(viewsets.ViewSet):
    """provider/profile/ GET, PATCH (permitted fields only) · provider/profile/schedule/ GET, POST, DELETE ·
    provider/profile/apply/ POST"""

    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        return Response(doctor_data(services.with_ratings(Doctor.objects.filter(pk=_provider(request).pk)).get(),
                                    full=True))

    @action(detail=False, methods=['patch'], url_path='update')
    def update_profile(self, request):
        forbidden = set(request.data) - set(services.PROVIDER_EDITABLE)
        if forbidden:
            raise ValidationError({'detail': gettext('These fields cannot be changed here: {join}.').format(join=", ".join(sorted(forbidden)))})
        try:
            services.update_provider_profile(_account(request), dict(request.data), request=request._request)
        except (services.DoctorsError, DjangoValidationError) as exc:
            raise _err(exc)
        return self.list(request)

    @action(detail=False, methods=['get', 'post', 'delete'])
    def schedule(self, request):
        doctor = _provider(request)
        if request.method == 'POST':
            kind = request.data.get('type')
            try:
                if kind in ('hours', 'break'):
                    model = WorkingHours if kind == 'hours' else ScheduleBreak
                    obj = model(doctor=doctor, weekday=int(request.data.get('weekday')),
                                start_time=datetime.time.fromisoformat(request.data.get('start_time')),
                                end_time=datetime.time.fromisoformat(request.data.get('end_time')))
                elif kind == 'off':
                    obj = TimeOff(doctor=doctor, start_date=datetime.date.fromisoformat(request.data.get('start_date')),
                                  end_date=datetime.date.fromisoformat(request.data.get('end_date')),
                                  note=str(request.data.get('note') or '')[:120])
                else:
                    raise ValidationError({'type': gettext('Use hours, break or off.')})
                obj.full_clean(exclude=['doctor'])
            except (TypeError, ValueError):
                raise ValidationError({'detail': gettext('Invalid weekday, time or date.')})
            except DjangoValidationError as exc:
                raise _err(exc)
            obj.save()
        elif request.method == 'DELETE':
            model = {'hours': WorkingHours, 'break': ScheduleBreak, 'off': TimeOff}.get(request.data.get('type'))
            if model is None or not model.objects.filter(pk=request.data.get('id') or 0, doctor=doctor).delete()[0]:
                raise NotFound()
        return Response({
            'timezone': doctor.timezone, 'appointment_minutes': doctor.appointment_minutes,
            'hours': [{'id': h.pk, 'weekday': h.weekday, 'start_time': h.start_time, 'end_time': h.end_time,
                       'clinic': h.clinic_id} for h in doctor.working_hours.all()],
            'breaks': [{'id': b.pk, 'weekday': b.weekday, 'start_time': b.start_time, 'end_time': b.end_time}
                       for b in doctor.breaks.all()],
            'time_off': [{'id': t.pk, 'start_date': t.start_date, 'end_date': t.end_date, 'note': t.note}
                         for t in doctor.time_off.all()]})

    @action(detail=False, methods=['post'])
    def apply(self, request):
        from .forms import ApplicationForm
        form = ApplicationForm({k: v for k, v in request.data.items() if not isinstance(v, (list, dict))})
        if not form.is_valid():
            raise ValidationError(form.errors)
        try:
            application = services.apply_as_provider(_account(request), form.cleaned_data, request=request._request)
        except services.DoctorsError as exc:
            raise _err(exc)
        return Response({'id': application.pk, 'status': application.status}, status=status.HTTP_201_CREATED)
