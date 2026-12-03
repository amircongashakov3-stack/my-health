"""Web views. Three areas with separate rules:

* directory (namespace ``doctors``): reference data; always the account; no
  patient information is ever shown (reviews are anonymous).
* patient (namespace ``appointments`` — a MEDICAL namespace): ``request.user``
  is the medical profile resolved by Family Health (own or a family member's,
  with the role checked for writes); ``request.account`` acted.
* provider (namespace ``provider``): only an account approved by staff, and
  only its own doctor profile's appointments and conversations.
"""

import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_http_methods, require_POST

from apps.pharmacies.models import CityLocation
from apps.prescriptions.views import _private_headers

from . import scheduling, services
from .forms import (AppointmentRequestForm, ApplicationForm, ClinicSearchForm, DoctorSearchForm, HoursForm,
                    MessageForm, ProviderProfileForm, ReviewForm, TimeOffForm)
from .models import (Appointment, Clinic, Conversation, Doctor, ProviderApplication, Review, ScheduleBreak, TimeOff,
                     WorkingHours)
from django.utils.translation import gettext


def _account(request):
    return getattr(request, 'account', request.user)


def _messages_for(request, exc):
    for errors in getattr(exc, 'message_dict', {'': exc.messages}).values():
        for error in errors:
            messages.error(request, error)


# ================================================================ directory

def _city(request, form):
    city = form.cleaned_data.get('city') if form.is_valid() else None
    return city or _account(request).city


def _map_config(city, clinics):
    centre = CityLocation.objects.filter(city=city).first() if city else None
    return {'points': services.map_points(clinics),
            'center': [float(centre.latitude), float(centre.longitude)] if centre else None,
            'tile_url': settings.MAP_TILE_URL, 'attribution': settings.MAP_ATTRIBUTION,
            'link_prefix': '/app/clinics/', 'demo_label': gettext('DEMO — not a real clinic')}


@login_required
def doctor_list(request):
    form = DoctorSearchForm(request.GET or None)
    city = _city(request, form)
    doctors, currency = [], ''
    if city is not None and (form.is_valid() or not request.GET):
        data = form.cleaned_data if form.is_valid() else {}
        doctors, currency = services.search_doctors(
            city, q=data.get('q', ''), specialty=data.get('specialty'), language=data.get('language', ''),
            max_price=data.get('max_price'), verified=True if data.get('verified') else None,
            sort=data.get('sort') or 'name')
    page = Paginator(doctors, 20).get_page(request.GET.get('page'))
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'doctors/doctor_list.html', {'form': form, 'city': city, 'page': page,
                                                        'currency': currency, 'query': query.urlencode(),
                                                        'has_demo': any(d.is_demo for d in page.object_list)})


@login_required
def doctor_detail(request, pk):
    doctor = get_object_or_404(services.with_ratings(Doctor.objects.filter(is_active=True)), pk=pk)
    today = timezone.now().astimezone(doctor.tz).date()
    week = [(today + datetime.timedelta(days=i)) for i in range(7)]
    availability = [(day, len(scheduling.day_slots(doctor, day))) for day in week]
    reviews = doctor.reviews.filter(status=Review.Status.PUBLISHED)[:20]
    return render(request, 'doctors/doctor_detail.html', {
        'doctor': doctor, 'availability': availability, 'reviews': reviews,
        'has_schedule': doctor.working_hours.exists(), 'source_label': services.source_label(doctor.source),
        'verification': doctor.verifications.filter(revoked_at__isnull=True).first(),
        'can_message': services.can_message(doctor)})


@login_required
def doctor_photo(request, pk):
    doctor = get_object_or_404(Doctor, pk=pk, is_active=True)
    if not doctor.photo:
        raise Http404
    return _private_headers(FileResponse(doctor.photo.open('rb'), content_type='image/jpeg'))


@login_required
def clinic_list(request, map_view=False):
    form = ClinicSearchForm(request.GET or None)
    city = _city(request, form)
    clinics = []
    if city is not None:
        data = form.cleaned_data if form.is_valid() else {}
        clinics = services.search_clinics(city, q=data.get('q', ''), kind=data.get('kind', ''),
                                          specialty=data.get('specialty'))
    page = Paginator(clinics, 20).get_page(request.GET.get('page'))
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'doctors/clinic_list.html', {
        'form': form, 'city': city, 'page': page, 'query': query.urlencode(), 'map_view': map_view,
        'map_config': _map_config(city, clinics), 'clinic_count': len(clinics),
        'has_demo': any(c.is_demo for c in clinics)})


@login_required
def clinic_map(request):
    return clinic_list(request, map_view=True)


@login_required
def clinic_detail(request, pk):
    clinic = get_object_or_404(services.with_ratings(Clinic.objects.filter(is_active=True)), pk=pk)
    return render(request, 'doctors/clinic_detail.html', {
        'clinic': clinic, 'doctors': clinic.doctors.filter(is_active=True).prefetch_related('specialties'),
        'reviews': clinic.reviews.filter(status=Review.Status.PUBLISHED)[:20],
        'source_label': services.source_label(clinic.source), 'map_config': _map_config(clinic.city, [clinic]),
        'directions': (f'https://www.openstreetmap.org/directions?to={clinic.latitude}%2C{clinic.longitude}'
                       if clinic.has_location else '')})


@login_required
def specialty_list(request):
    city = _account(request).city
    rows = []
    for specialty in services.specialties():
        count = services.doctors_in_city(city).filter(specialties=specialty).count() if city else None
        rows.append((specialty, count))
    return render(request, 'doctors/specialties.html', {'rows': rows, 'city': city})


@login_required
@require_POST
def review_report(request, pk):
    review = get_object_or_404(Review, pk=pk, status=Review.Status.PUBLISHED)
    try:
        services.report_review(_account(request), review, request.POST.get('reason', ''), request=request)
        messages.success(request, gettext('Thank you. The review is hidden until a moderator checks it.'))
    except (services.DoctorsError, ValidationError) as exc:
        messages.error(request, str(exc) if isinstance(exc, services.DoctorsError) else ' '.join(exc.messages))
    return redirect('doctors:doctor', pk=review.doctor_id)


# ================================================================ patient (medical namespace)

def _own_appointment(request, pk):
    """Appointment of the open medical profile only (Family Health resolved it)."""
    return get_object_or_404(Appointment.objects.select_related('doctor', 'clinic', 'doctor__source'),
                             pk=pk, patient=request.user)


@login_required
def appointment_list(request):
    now = timezone.now()
    qs = Appointment.objects.filter(patient=request.user).select_related('doctor', 'clinic')
    return render(request, 'doctors/appointments.html', {
        'upcoming': qs.filter(ends_at__gte=now, status__in=['requested', 'confirmed']).order_by('starts_at'),
        'past': qs.exclude(ends_at__gte=now, status__in=['requested', 'confirmed']).order_by('-starts_at')[:50],
        'is_provider': services.provider_doctor(_account(request)) is not None})


@login_required
@require_http_methods(['GET', 'POST'])
def appointment_new(request):
    doctor = get_object_or_404(Doctor.objects.filter(is_active=True), pk=request.GET.get('doctor') or
                               request.POST.get('doctor') or 0)
    today = timezone.now().astimezone(doctor.tz).date()
    day = parse_date(request.GET.get('date') or '') or today
    form = AppointmentRequestForm(request.POST or None, doctor=doctor)
    if request.method == 'POST' and form.is_valid():
        try:
            appointment = services.request_appointment(
                request.user, _account(request), doctor, form.cleaned_data['starts_at'],
                clinic=form.cleaned_data.get('clinic'), kind=form.cleaned_data['kind'],
                reason=form.cleaned_data.get('reason', ''), request=request)
        except (ValidationError, services.DoctorsError) as exc:
            if isinstance(exc, ValidationError):
                _messages_for(request, exc)
            else:
                messages.error(request, str(exc))
        else:
            messages.success(request, gettext('Request sent. It is NOT a confirmed appointment until the provider confirms it.')
                             + (gettext(' This is a DEMO doctor: the request is simulated and nothing is booked.')
                                if appointment.is_simulated else ''))
            return redirect('appointments:detail', pk=appointment.pk)
    days = [today + datetime.timedelta(days=i) for i in range(14)]
    slots = scheduling.day_slots(doctor, day)
    return render(request, 'doctors/appointment_new.html', {
        'doctor': doctor, 'form': form, 'day': day, 'days': days, 'slots': slots,
        'tz_name': doctor.timezone, 'has_schedule': doctor.working_hours.exists()})


@login_required
def appointment_detail(request, pk):
    appointment = _own_appointment(request, pk)
    return render(request, 'doctors/appointment_detail.html', {
        'a': appointment, 'events': appointment.events.select_related('actor'),
        'review_form': ReviewForm() if services.can_review(request.user, appointment) else None,
        'review': Review.objects.filter(appointment=appointment).first(),
        'can_message': services.can_message(appointment.doctor) and appointment.status != 'rejected',
        'can_cancel': appointment.status in ('requested', 'confirmed')})


@login_required
@require_POST
def appointment_cancel(request, pk):
    appointment = _own_appointment(request, pk)
    try:
        services.change_status(appointment, Appointment.Status.CANCELLED, _account(request), 'patient',
                               note=request.POST.get('note', ''), request=request)
        messages.success(request, gettext('Appointment cancelled.'))
    except services.DoctorsError as exc:
        messages.error(request, str(exc))
    return redirect('appointments:detail', pk=pk)


@login_required
@require_POST
def appointment_review(request, pk):
    appointment = _own_appointment(request, pk)
    form = ReviewForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext('Choose a rating from 1 to 5.'))
        return redirect('appointments:detail', pk=pk)
    try:
        services.create_review(request.user, _account(request), appointment, form.cleaned_data['rating'],
                               form.cleaned_data.get('comment', ''), request=request)
        messages.success(request, gettext('Thank you for your review.'))
    except (services.DoctorsError, ValidationError) as exc:
        messages.error(request, str(exc) if isinstance(exc, services.DoctorsError) else ' '.join(exc.messages))
    return redirect('appointments:detail', pk=pk)


@login_required
@require_POST
def appointment_message(request, pk):
    appointment = _own_appointment(request, pk)
    try:
        conversation = services.start_conversation(request.user, _account(request), appointment, request=request)
    except services.DoctorsError as exc:
        messages.error(request, str(exc))
        return redirect('appointments:detail', pk=pk)
    return redirect('appointments:conversation', pk=conversation.pk)


@login_required
def conversation_list(request):
    conversations = list(Conversation.objects.filter(patient=request.user).select_related('doctor'))
    return render(request, 'doctors/conversations.html', {
        'rows': [(c, services.unread(c, 'patient')) for c in conversations], 'side': 'patient',
        'note': services.EMERGENCY_NOTE})


def _chat(request, conversation, role, back):
    form = MessageForm(request.POST or None)
    if request.method == 'POST':
        if request.POST.get('do') == 'close':
            services.close_conversation(conversation, _account(request), role, request=request)
            messages.info(request, gettext('Conversation closed.'))
            return redirect(request.path)
        if form.is_valid():
            try:
                services.send_message(conversation, _account(request), role, form.cleaned_data['body'], request=request)
                return redirect(request.path)
            except (services.DoctorsError, ValidationError) as exc:
                messages.error(request, str(exc) if isinstance(exc, services.DoctorsError) else ' '.join(exc.messages))
    services.mark_read(conversation, role)
    return render(request, 'doctors/chat.html', {
        'c': conversation, 'messages_list': conversation.messages.select_related('sender'), 'form': form,
        'side': role, 'back': back, 'note': services.EMERGENCY_NOTE})


@login_required
@require_http_methods(['GET', 'POST'])
def conversation_detail(request, pk):
    conversation = get_object_or_404(Conversation.objects.select_related('doctor'), pk=pk, patient=request.user)
    return _chat(request, conversation, 'patient', 'appointments:conversations')


# ================================================================ provider

def _provider(request):
    doctor = services.provider_doctor(_account(request))
    if doctor is None:
        raise Http404
    return doctor


@login_required
@require_http_methods(['GET', 'POST'])
def provider_home(request):
    account = _account(request)
    doctor = services.provider_doctor(account)
    if doctor is None:
        form = ApplicationForm(request.POST or None)
        if request.method == 'POST' and form.is_valid():
            try:
                services.apply_as_provider(account, form.cleaned_data, request=request)
                messages.success(request, gettext('Application sent. MY HEALTH staff will review it; you will get provider '
                                          'access only after approval.'))
                return redirect('provider:home')
            except services.DoctorsError as exc:
                messages.error(request, str(exc))
        return render(request, 'doctors/provider_apply.html', {
            'form': form, 'applications': ProviderApplication.objects.filter(user=account)[:5]})
    now = timezone.now()
    qs = doctor.appointments.select_related('clinic', 'patient')
    return render(request, 'doctors/provider_home.html', {
        'doctor': doctor,
        'requested': qs.filter(status='requested', starts_at__gte=now).order_by('starts_at'),
        'confirmed': qs.filter(status='confirmed').order_by('starts_at'),
        'recent': qs.exclude(status__in=['requested', 'confirmed']).order_by('-starts_at')[:20],
        'unread': sum(services.unread(c, 'provider') for c in doctor.conversations.filter(status='open'))})


@login_required
@require_POST
def provider_action(request, pk, action):
    doctor = _provider(request)
    appointment = get_object_or_404(Appointment, pk=pk, doctor=doctor)
    target = {'confirm': 'confirmed', 'reject': 'rejected', 'complete': 'completed', 'cancel': 'cancelled'}.get(action)
    if target is None:
        raise Http404
    try:
        services.change_status(appointment, target, _account(request), 'provider', note=request.POST.get('note', ''),
                               request=request)
        messages.success(request, gettext('Appointment {target}.').format(target=target))
    except services.DoctorsError as exc:
        messages.error(request, str(exc))
    return redirect('provider:home')


@login_required
@require_http_methods(['GET', 'POST'])
def provider_schedule(request):
    doctor = _provider(request)
    hours_form, off_form = HoursForm(prefix='h'), TimeOffForm(prefix='t')
    if request.method == 'POST':
        do = request.POST.get('do')
        if do in ('hours', 'break'):
            hours_form = HoursForm(request.POST, prefix='h')
            if hours_form.is_valid():
                model = WorkingHours if do == 'hours' else ScheduleBreak
                model.objects.create(doctor=doctor, **hours_form.cleaned_data)
                messages.success(request, gettext('Saved.'))
                return redirect('provider:schedule')
        elif do == 'off':
            off_form = TimeOffForm(request.POST, prefix='t')
            if off_form.is_valid():
                TimeOff.objects.create(doctor=doctor, **off_form.cleaned_data)
                messages.success(request, gettext('Saved.'))
                return redirect('provider:schedule')
        elif do in ('del-hours', 'del-break', 'del-off'):
            model = {'del-hours': WorkingHours, 'del-break': ScheduleBreak, 'del-off': TimeOff}[do]
            get_object_or_404(model, pk=request.POST.get('id') or 0, doctor=doctor).delete()
            messages.success(request, gettext('Removed.'))
            return redirect('provider:schedule')
    return render(request, 'doctors/provider_schedule.html', {
        'doctor': doctor, 'hours': doctor.working_hours.all(), 'breaks': doctor.breaks.all(),
        'time_off': doctor.time_off.all(), 'hours_form': hours_form, 'off_form': off_form})


@login_required
@require_http_methods(['GET', 'POST'])
def provider_profile(request):
    doctor = _provider(request)
    form = ProviderProfileForm(request.POST or None, instance=doctor)
    if request.method == 'POST' and form.is_valid():
        try:
            services.update_provider_profile(_account(request), {k: form.cleaned_data[k] for k in form.changed_data},
                                             request=request)
            messages.success(request, gettext('Profile saved.'))
            return redirect('provider:profile')
        except ValidationError as exc:
            _messages_for(request, exc)
    return render(request, 'doctors/provider_profile.html', {'doctor': doctor, 'form': form})


@login_required
def provider_conversations(request):
    doctor = _provider(request)
    conversations = list(doctor.conversations.select_related('patient'))
    return render(request, 'doctors/conversations.html', {
        'rows': [(c, services.unread(c, 'provider')) for c in conversations], 'side': 'provider',
        'note': services.EMERGENCY_NOTE})


@login_required
@require_http_methods(['GET', 'POST'])
def provider_conversation(request, pk):
    doctor = _provider(request)
    conversation = get_object_or_404(Conversation.objects.select_related('patient'), pk=pk, doctor=doctor)
    return _chat(request, conversation, 'provider', 'provider:conversations')

