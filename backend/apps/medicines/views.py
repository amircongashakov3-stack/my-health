from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.prescriptions.models import Prescription, PrescriptionItem
from apps.reminders import services as reminder_services
from apps.reminders.models import DoseEvent, Schedule

from . import services
from .forms import MedicationForm, ScheduleForm, StockForm
from .models import Medication
from django.utils.translation import gettext


def _with_state(dose, now):
    dose.ui_state = dose.state(now)
    return dose


def own_medication(request, pk):
    return get_object_or_404(Medication, pk=pk, user=request.user)


def confirmed_item(request, item_id):
    """A prescription item can seed a medicine only from the user's own
    *confirmed* prescription, and only once the user ticked it as checked."""
    return get_object_or_404(
        PrescriptionItem.objects.select_related('prescription'), pk=item_id,
        prescription__user=request.user, prescription__status=Prescription.Status.CONFIRMED,
        verified=True)


@login_required
def medication_list(request):
    reminder_services.auto_complete_finished(request.user)
    meds = list(Medication.objects.filter(user=request.user).prefetch_related('schedules'))
    return render(request, 'medicines/list.html', {
        'active': [m for m in meds if m.status == Medication.Status.ACTIVE],
        'paused': [m for m in meds if m.status == Medication.Status.PAUSED],
        'completed': [m for m in meds if m.status == Medication.Status.COMPLETED],
        'total': len(meds),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def medication_add(request):
    item = None
    item_id = request.GET.get('from_item') or request.POST.get('from_item')
    if item_id:
        if not str(item_id).isdigit():
            raise Http404
        item = confirmed_item(request, int(item_id))
    initial = {'start_date': timezone.localdate()}
    if item is not None:
        initial.update(name=item.medicine_name, strength=item.strength, form=item.form,
                       instructions=item.instructions)
        if item.form in {'tablet', 'capsule'}:
            initial['unit'] = item.form
    form = MedicationForm(request.POST or None, initial=initial, from_prescription=item is not None)
    if request.method == 'POST' and form.is_valid():
        medication = services.create_medication(
            request.user, form.service_data(), source_item=item,
            details_confirmed=item is not None, request=request)
        messages.success(request, gettext('{display_name} added. Now set the times you take it.').format(display_name=medication.display_name))
        return redirect('medicines:schedule', pk=medication.pk)
    return render(request, 'medicines/form.html', {'form': form, 'item': item, 'is_edit': False})


@login_required
@require_http_methods(['GET', 'POST'])
def medication_edit(request, pk):
    medication = own_medication(request, pk)
    form = MedicationForm(request.POST or None, instance=medication)
    if request.method == 'POST' and form.is_valid():
        data = form.service_data()
        fresh = own_medication(request, pk)
        changed = services.update_medication(fresh, data, request=request)
        reminder_services.ensure_doses(request.user)  # dates may have changed
        messages.success(request, gettext('Medicine updated.') if changed else gettext('No changes to save.'))
        return redirect('medicines:detail', pk=pk)
    return render(request, 'medicines/form.html', {'form': form, 'is_edit': True, 'medication': medication})


@login_required
def medication_detail(request, pk):
    medication = own_medication(request, pk)
    reminder_services.ensure_doses(request.user)
    now = timezone.now()
    recent = list(medication.doses.filter(scheduled_for__lte=now)
                  .select_related('schedule').order_by('-scheduled_for')[:10])
    return render(request, 'medicines/detail.html', {
        'medication': medication,
        'schedules': medication.schedules.all(),
        'recent': [_with_state(d, now) for d in recent],
        'adjustments': medication.adjustments.all()[:8],
        'next_dose': medication.doses.filter(status=DoseEvent.Status.PENDING, scheduled_for__gt=now)
                                     .order_by('scheduled_for').first(),
    })


@login_required
@require_POST
def medication_status(request, pk):
    medication = own_medication(request, pk)
    status = request.POST.get('status')
    if status not in Medication.Status.values:
        raise Http404
    services.set_status(medication, status, request=request)
    reminder_services.ensure_doses(request.user)
    labels = {'active': 'resumed', 'paused': 'paused', 'completed': 'marked as completed'}
    messages.success(request, f'{medication.display_name} {labels[status]}.')
    return redirect('medicines:detail', pk=pk)


@login_required
@require_http_methods(['GET', 'POST'])
def medication_delete(request, pk):
    medication = own_medication(request, pk)
    if request.method == 'POST':
        name = medication.display_name
        services.delete_medication(medication, request=request)
        messages.success(request, gettext('{name} and its reminders were deleted.').format(name=name))
        return redirect('medicines:list')
    return render(request, 'medicines/confirm_delete.html', {'medication': medication})


@login_required
@require_http_methods(['GET', 'POST'])
def schedule(request, pk):
    medication = own_medication(request, pk)
    form = ScheduleForm(request.POST or None, medication=medication)
    if request.method == 'POST' and form.is_valid():
        item = form.save(commit=False)
        if 'confirm_schedule' in form.cleaned_data:
            item.confirmed_at = timezone.now()
        item.save()
        log_action(AuditLog.Action.SCHEDULE_UPDATE, request=request, medication_id=medication.pk,
                   schedule_id=item.pk, change='added')
        reminder_services.ensure_doses(request.user)
        messages.success(request, gettext('Reminder at {time_of_day:%H:%M} added.').format(time_of_day=item.time_of_day))
        return redirect('medicines:schedule', pk=pk)
    return render(request, 'medicines/schedule.html', {
        'medication': medication, 'schedules': medication.schedules.all(), 'form': form,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def schedule_edit(request, pk, sid):
    medication = own_medication(request, pk)
    item = get_object_or_404(Schedule, pk=sid, medication=medication)
    form = ScheduleForm(request.POST or None, instance=item, medication=medication)
    if request.method == 'POST' and form.is_valid():
        item = form.save(commit=False)
        if 'confirm_schedule' in form.cleaned_data:
            item.confirmed_at = timezone.now()
        item.save()
        log_action(AuditLog.Action.SCHEDULE_UPDATE, request=request, medication_id=medication.pk,
                   schedule_id=item.pk, change='edited')
        reminder_services.ensure_doses(request.user)  # untouched future doses follow
        messages.success(request, gettext('Reminder updated. Doses already recorded are not changed.'))
        return redirect('medicines:schedule', pk=pk)
    return render(request, 'medicines/schedule_edit.html', {
        'medication': medication, 'item': item, 'form': form,
    })


@login_required
@require_POST
def schedule_delete(request, pk, sid):
    medication = own_medication(request, pk)
    item = get_object_or_404(Schedule, pk=sid, medication=medication)
    now = timezone.now()
    item.doses.filter(status=DoseEvent.Status.PENDING, snooze_count=0, scheduled_for__gt=now).delete()
    item.delete()  # recorded doses stay in history (schedule set to NULL)
    log_action(AuditLog.Action.SCHEDULE_UPDATE, request=request, medication_id=medication.pk,
               schedule_id=sid, change='deleted')
    messages.success(request, gettext('Reminder removed. Your recorded doses stay in the history.'))
    return redirect('medicines:schedule', pk=pk)


@login_required
@require_http_methods(['GET', 'POST'])
def inventory(request):
    meds = Medication.objects.filter(user=request.user).exclude(status=Medication.Status.COMPLETED)
    forms_by_id = {}
    if request.method == 'POST':
        medication_id = request.POST.get('medication', '')
        if not medication_id.isdigit():
            raise Http404
        medication = own_medication(request, int(medication_id))
        form = StockForm(request.POST, prefix=f'm{medication.pk}')
        if form.is_valid():
            quantity, note = form.cleaned_data['quantity'], form.cleaned_data['note']
            if form.cleaned_data['action'] == 'refill':
                services.add_stock(medication, quantity, note=note, request=request)
            else:
                services.set_stock(medication, quantity, note=note, request=request)
            reminder_services._check_low_stock(medication)
            messages.success(request, gettext('Stock of {display_name} updated.').format(display_name=medication.display_name))
            return redirect('medicines:inventory')
        forms_by_id[medication.pk] = form
        messages.error(request, gettext('Please correct the amount.'))
    rows = [(m, forms_by_id.get(m.pk) or StockForm(prefix=f'm{m.pk}')) for m in meds]
    return render(request, 'medicines/inventory.html', {
        'rows': rows,
        'low': [m for m in meds if m.is_low_stock],
    })
