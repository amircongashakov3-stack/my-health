"""Notification center pages (namespace ``notifications``).

Account-level, NOT a medical namespace: the center lists the account's own
notifications across the profiles it may see, and checks access per item
(``services.can_view``). Opening a notification about another profile never
switches the profile by GET — a confirmation page re-checks access and
switches with a POST.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.models import TIMEZONE_CHOICES
from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.family.middleware import SESSION_KEY

from . import channels, scheduler, services
from .models import Category, Notification, NotificationSettings
from django.utils.translation import gettext, gettext_lazy, ngettext


def _account(request):
    return getattr(request, 'account', request.user)


def _own(request, pk):
    item = Notification.objects.select_related('profile').filter(pk=pk).first()
    if item is None or not services.can_view(item, _account(request)) or item.cancelled_at:
        raise Http404
    return item


def filtered(account, params):
    qs = services.visible_qs(account).select_related('profile')
    category = params.get('category', '')
    if category in Category.values:
        qs = qs.filter(category=category)
    else:
        category = ''
    status = params.get('status', 'all')
    if status == 'unread':
        qs = qs.filter(read_at__isnull=True)
    elif status == 'read':
        qs = qs.filter(read_at__isnull=False)
    else:
        status = 'all'
    return qs, category, status


@login_required
def notification_list(request):
    account = _account(request)
    scheduler.produce_for_account(account)
    qs, category, status = filtered(account, request.GET)
    page = Paginator(qs, 20).get_page(request.GET.get('page'))
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'notifications/list.html', {
        'page': page, 'category': category, 'status': status, 'categories': Category.choices,
        'query': query.urlencode(), 'unread': services.unread_count(account), 'icons': services.ICONS,
        'items': [(n, services.link_url(n), services.ICONS.get(n.category, 'bell')) for n in page.object_list]})


@login_required
@require_http_methods(['GET', 'POST'])
def notification_open(request, pk):
    account = _account(request)
    item = _own(request, pk)
    target = services.link_url(item)
    needs_profile = services.opens_medical_page(item) and item.profile_id is not None
    current = request.session.get(SESSION_KEY)
    wanted = None
    if needs_profile and item.profile_id != account.pk:
        member = next((m for m in services._members_of(item.profile) if _access(account, m.pk) is not None), None)
        if member is None:
            raise Http404
        wanted = member.pk
    if needs_profile and (current or None) != wanted:
        if request.method == 'POST':
            if wanted is None:
                request.session.pop(SESSION_KEY, None)
            else:
                request.session[SESSION_KEY] = wanted
            log_action(AuditLog.Action.FAMILY_SWITCH, request=request, user=account, member=wanted, via='notification')
        else:
            return render(request, 'notifications/open_confirm.html', {'item': item, 'own': wanted is None})
    if item.read_at is None:
        services.mark_read(item)
    return redirect(target)


def _access(account, member_id):
    from apps.family import services as family
    return family.access_for(account, member_id)


@login_required
@require_POST
def notification_mark(request, pk):
    item = _own(request, pk)
    services.mark_read(item, read=request.POST.get('do', 'read') != 'unread')
    return redirect(request.POST.get('next') if str(request.POST.get('next', '')).startswith('/app/notifications/')
                    else 'notifications:list')


@login_required
@require_POST
def notification_dismiss(request, pk):
    services.dismiss(_own(request, pk))
    messages.success(request, gettext('Notification removed.'))
    return redirect('notifications:list')


@login_required
@require_POST
def read_all(request):
    category = request.POST.get('category', '')
    count = services.mark_all_read(_account(request), category if category in Category.values else None)
    messages.success(request, ngettext('%(count)d notification marked as read.', '%(count)d notifications marked as read.', count) % {'count': count})
    return redirect('notifications:list')


class SettingsForm(forms.ModelForm):
    timezone = forms.ChoiceField(choices=[('', gettext_lazy('Same as my account'))] + list(TIMEZONE_CHOICES), required=False)

    class Meta:
        model = NotificationSettings
        fields = ('quiet_hours_enabled', 'quiet_start', 'quiet_end', 'timezone', 'show_details_in_external',
                  'dose_lead_minutes', 'unrecorded_dose_reminders', 'course_end_reminders', 'appointment_lead_hours',
                  'family_notifications')
        widgets = {'quiet_start': forms.TimeInput(attrs={'type': 'time'}),
                   'quiet_end': forms.TimeInput(attrs={'type': 'time'})}
        labels = {'quiet_start': gettext_lazy('Quiet hours start'), 'quiet_end': gettext_lazy('Quiet hours end'),
                  'show_details_in_external': gettext_lazy('Show medicine names and other details outside the app '
                                              '(browser pop-ups and lock screen, e-mail, push)'),
                  'dose_lead_minutes': gettext_lazy('Remind me before a dose (minutes, 0 = off)'),
                  'appointment_lead_hours': gettext_lazy('Remind me before an appointment (hours, 0 = off)'),
                  'family_notifications': gettext_lazy('Notify me about family profiles I help manage (editor/caregiver)')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'input')

    def clean_dose_lead_minutes(self):
        value = self.cleaned_data['dose_lead_minutes']
        if value > 240:
            raise forms.ValidationError(gettext('At most 240 minutes.'))
        return value

    def clean_appointment_lead_hours(self):
        value = self.cleaned_data['appointment_lead_hours']
        if value > 168:
            raise forms.ValidationError(gettext('At most 168 hours (7 days).'))
        return value


@login_required
@require_http_methods(['GET', 'POST'])
def notification_settings(request):
    account = _account(request)
    prefs = services.get_settings(account)
    form = SettingsForm(request.POST or None, instance=prefs)
    available = {c['channel']: c['available'] for c in channels.availability()}
    if request.method == 'POST':
        errors = []
        for value, _ in Category.choices:
            try:
                services.set_preference(
                    account, value, in_app=request.POST.get(f'{value}-in_app') == 'on' or value in services.ESSENTIAL,
                    email=request.POST.get(f'{value}-email') == 'on', push=request.POST.get(f'{value}-push') == 'on')
            except services.NotificationError as exc:
                errors.append(str(exc))
        if form.is_valid() and not errors:
            form.save()
            log_action(AuditLog.Action.PROFILE_UPDATE, request=request, user=account, section='notifications')
            messages.success(request, gettext('Notification settings saved.'))
            return redirect('notifications:settings')
        for error in errors:
            messages.error(request, error)
    return render(request, 'notifications/settings.html', {
        'form': form, 'rows': services.preferences_table(account), 'available': available,
        'channels': channels.availability()})
