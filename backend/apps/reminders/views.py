import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.medicines.models import Medication

from . import services
from .models import DoseEvent, Notification
from django.utils.translation import gettext, gettext_lazy

MISSED_DOSE_NOTE = (gettext_lazy('If you missed a dose, follow the instructions from your doctor, your '
                    'pharmacist or the medicine leaflet. MY HEALTH does not give dosing advice.'))


def _safe_next(request, default):
    target = request.POST.get('next', '')
    if target.startswith('/app/') and '//' not in target and '\\' not in target:
        return target
    return default


@login_required
def today(request):
    services.collect_notifications(request.user)
    overview = services.today_overview(request.user)
    has_meds = Medication.objects.filter(user=request.user, status=Medication.Status.ACTIVE).exists()
    has_schedules = Medication.objects.filter(user=request.user, status=Medication.Status.ACTIVE,
                                              schedules__isnull=False).exists()
    now = overview['now']
    for dose in overview['doses']:
        dose.ui_state = dose.state(now)
    tomorrow = overview['today'] + datetime.timedelta(days=1)
    return render(request, 'reminders/today.html', {
        **overview,
        'has_meds': has_meds, 'has_schedules': has_schedules,
        'tomorrow_doses': list(services.doses_for_day(request.user, tomorrow)),
        'snooze_choices': services.SNOOZE_CHOICES,
        'missed_note': MISSED_DOSE_NOTE,
        'groups': [
            ('due', 'Due now', [d for d in overview['doses'] if d.state(now) == 'due']),
            ('upcoming', 'Later today', [d for d in overview['doses'] if d.state(now) == 'upcoming']),
            ('not_recorded', 'Not recorded', [d for d in overview['doses'] if d.state(now) == 'not_recorded']),
            ('done', 'Recorded', [d for d in overview['doses'] if d.status != DoseEvent.Status.PENDING]),
        ],
    })


@login_required
@require_POST
def dose_action(request, pk, action):
    try:
        dose = DoseEvent.objects.select_related('medication').get(pk=pk, user=request.user)
    except DoseEvent.DoesNotExist:
        raise Http404
    target = _safe_next(request, '/app/reminders/')
    name = dose.medication.display_name
    try:
        if action == 'taken':
            changed, shortfall = services.mark_taken(dose, actor=getattr(request, 'account', request.user))
            if changed:
                messages.success(request, gettext('{name}: recorded as taken.').format(name=name))
                if shortfall:
                    messages.warning(request, gettext('Your recorded stock of {name} was lower than this dose. Please update it on the Inventory page.').format(name=name))
            else:
                messages.info(request, gettext('{name} was already recorded.').format(name=name))
        elif action == 'skipped':
            changed = services.mark_skipped(dose, actor=getattr(request, 'account', request.user))
            messages.info(request, gettext('{name}: recorded as skipped. {MISSED_DOSE_NOTE}').format(name=name, MISSED_DOSE_NOTE=MISSED_DOSE_NOTE) if changed
                          else gettext('{name} was already recorded as skipped.').format(name=name))
        elif action == 'snooze':
            minutes = request.POST.get('minutes', '')
            services.snooze(dose, int(minutes) if minutes.isdigit() else 0)
            local = timezone.localtime(dose.snoozed_until)
            messages.info(request, gettext('{name}: reminder snoozed until {local:%H:%M}.').format(name=name, local=local))
        elif action == 'undo':
            if services.undo(dose):
                messages.info(request, gettext('{name}: record removed. The dose is “not recorded” again.').format(name=name))
        else:
            raise Http404
    except services.DoseActionError as exc:
        messages.error(request, str(exc))
    return redirect(target)


@login_required
def history(request):
    services.ensure_doses(request.user)
    now = timezone.now()
    qs = (DoseEvent.objects.filter(user=request.user, scheduled_for__lte=now)
          .select_related('medication').order_by('-scheduled_for', '-id'))
    meds = Medication.objects.filter(user=request.user)
    medication = request.GET.get('medication', '')
    status = request.GET.get('status', '')
    if medication.isdigit():
        qs = qs.filter(medication_id=int(medication))
    if status in ('taken', 'skipped'):
        qs = qs.filter(status=status)
    elif status == 'not_recorded':
        qs = qs.filter(status=DoseEvent.Status.PENDING)
    page = Paginator(qs, 30).get_page(request.GET.get('page'))
    for dose in page.object_list:
        dose.ui_state = dose.state(now)
    query = request.GET.copy()
    query.pop('page', None)
    all_past = DoseEvent.objects.filter(user=request.user, scheduled_for__lte=now)
    return render(request, 'reminders/history.html', {
        'page': page, 'meds': meds, 'medication': medication, 'status': status,
        'query': query.urlencode(), 'now': now,
        'summary': {
            'taken': all_past.filter(status=DoseEvent.Status.TAKEN).count(),
            'skipped': all_past.filter(status=DoseEvent.Status.SKIPPED).count(),
            'not_recorded': all_past.filter(status=DoseEvent.Status.PENDING).count(),
        },
    })


@login_required
def notifications(request):
    services.collect_notifications(request.user)
    items = Notification.objects.filter(user=request.user)[:50]
    return render(request, 'reminders/notifications.html', {'items': items})


@login_required
@require_POST
def notifications_read(request):
    unread = Notification.objects.filter(user=request.user, read_at__isnull=True)
    ids = list(unread.values_list('pk', flat=True))
    unread.update(read_at=timezone.now())
    from apps.notifications.services import sync_legacy_read  # Stage 12: keep the center in sync
    sync_legacy_read(ids)
    messages.success(request, gettext('All notifications marked as read.'))
    return redirect('reminders:notifications')


@login_required
@require_POST
def notification_open(request, pk):
    item = get_object_or_404(Notification, pk=pk, user=request.user)
    if item.read_at is None:
        item.read_at = timezone.now()
        item.save(update_fields=['read_at'])
        from apps.notifications.services import sync_legacy_read  # Stage 12
        sync_legacy_read([item.pk])
    target = item.url if item.url.startswith('/app/') else '/app/reminders/notifications/'
    return redirect(target)
