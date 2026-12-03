from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.audit import log_action
from apps.core.models import AuditLog
from apps.health.models import HealthProfile, Measurement
from apps.prescriptions.views import _private_headers

from . import services
from .forms import LinkedMemberForm, MemberForm, NewMemberForm, RequestAccessForm, RoleForm, ShareForm
from .middleware import SESSION_KEY
from .models import FamilyAccess, FamilyInvitation, FamilyMember
from django.utils.translation import gettext, gettext_lazy

Role = FamilyAccess.Role


def _account(request):
    return getattr(request, 'account', request.user)


def _member_access(request, pk):
    """The account's active access to a member — 404 for everyone else
    (never reveals whether the profile exists)."""
    access = services.access_for(_account(request), pk)
    if access is None:
        raise Http404
    return access


def _owned_member(request, pk):
    """Owner of a dependent profile (also archived) or the inviter of a linked one."""
    account = _account(request)
    member = get_object_or_404(FamilyMember, pk=pk)
    if member.is_linked and member.owner_id == account.pk:
        return member
    if FamilyAccess.objects.filter(member=member, grantee=account, role=Role.OWNER, status='granted').exists():
        return member
    raise Http404


def _show_errors(form, exc):
    for field, errors in getattr(exc, 'message_dict', {'__all__': exc.messages}).items():
        for error in errors:
            form.add_error(field if field in form.fields else None, error)


@login_required
def dashboard(request):
    account = _account(request)
    accesses = services.accessible(account)
    cards = [{'access': a, 'member': a.member, 'summary': services.profile_summary(a.member.profile_user)}
             for a in accesses]
    return render(request, 'family/dashboard.html', {
        'me': {'summary': services.profile_summary(account)},
        'cards': cards,
        'received': services.received_invitations(account),
        'archived_count': FamilyMember.objects.filter(owner=account, archived_at__isnull=False).count(),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def member_add(request):
    account = _account(request)
    form = NewMemberForm(request.POST or None, request.FILES or None, initial={'timezone': account.timezone})
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                member = services.create_member(account, form.cleaned_data, request=request,
                                                photo=form.cleaned_data.get('photo'))
        except ValidationError as exc:
            _show_errors(form, exc)
        except services.FamilyError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, gettext('{full_name} was added. Nobody else can see this profile unless you share it.').format(full_name=member.full_name))
            return redirect('family:member', pk=member.pk)
    return render(request, 'family/member_form.html', {'form': form, 'creating': True})


@login_required
def member_detail(request, pk):
    access = _member_access(request, pk)
    member = access.member
    health = HealthProfile.objects.filter(user=member.profile_user).first()
    latest = {k: Measurement.objects.filter(user=member.profile_user, kind=k).order_by('-measured_at').first()
              for k in (Measurement.Kind.HEIGHT, Measurement.Kind.WEIGHT)}
    return render(request, 'family/member.html', {
        'access': access, 'member': member, 'health': health,
        'height': latest[Measurement.Kind.HEIGHT], 'weight': latest[Measurement.Kind.WEIGHT],
        'summary': services.profile_summary(member.profile_user),
        'can_edit': services.can_edit_card(access) or (member.is_linked and member.owner_id == _account(request).pk),
        'is_owner': access.role == Role.OWNER,
    })


@login_required
@require_http_methods(['GET', 'POST'])
def member_edit(request, pk):
    access = _member_access(request, pk)
    member = access.member
    account = _account(request)
    if member.is_linked:
        if member.owner_id != account.pk:
            raise Http404
        form = LinkedMemberForm(request.POST or None, initial={'relationship': member.relationship})
        if request.method == 'POST' and form.is_valid():
            services.update_member(account, member, form.cleaned_data, request=request)
            messages.success(request, gettext('Saved.'))
            return redirect('family:member', pk=pk)
        return render(request, 'family/member_form.html', {'form': form, 'member': member, 'linked': True})
    if not services.can_edit_card(access):
        raise Http404
    health = HealthProfile.objects.filter(user=member.profile_user).first()
    initial = {'full_name': member.full_name, 'date_of_birth': member.date_of_birth,
               'relationship': member.relationship, 'timezone': member.profile_user.timezone}
    if health:
        initial.update({f: getattr(health, f) for f in services.HEALTH_FIELDS})
    form = MemberForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                services.update_member(account, member, form.cleaned_data, request=request)
                if form.cleaned_data.get('photo'):
                    services.set_photo(account, member, form.cleaned_data['photo'], request=request)
        except ValidationError as exc:
            _show_errors(form, exc)
        except services.FamilyError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, gettext('{full_name}: details saved.').format(full_name=member.full_name))
            return redirect('family:member', pk=pk)
    return render(request, 'family/member_form.html', {'form': form, 'member': member})


@login_required
@require_http_methods(['GET', 'POST'])
def member_archive(request, pk):
    member = _owned_member(request, pk)
    if member.is_archived:
        return redirect('family:archived')
    if request.method == 'POST':
        try:
            services.archive_member(_account(request), member, request=request)
        except services.FamilyError as exc:
            messages.error(request, str(exc))
            return redirect('family:member', pk=pk)
        if request.session.get(SESSION_KEY) == member.pk:
            request.session.pop(SESSION_KEY, None)
        messages.success(request, gettext('{full_name} was archived. The profile can no longer be opened; nothing was deleted.').format(full_name=member.full_name))
        return redirect('family:dashboard')
    return render(request, 'family/archive_confirm.html', {'member': member})


@login_required
def archived(request):
    members = FamilyMember.objects.filter(owner=_account(request), archived_at__isnull=False)
    return render(request, 'family/archived.html', {'members': members})


@login_required
@require_POST
def member_restore(request, pk):
    member = _owned_member(request, pk)
    try:
        services.restore_member(_account(request), member, request=request)
    except services.FamilyError as exc:
        messages.error(request, str(exc))
        return redirect('family:archived')
    messages.success(request, gettext('{full_name} was restored.').format(full_name=member.full_name))
    return redirect('family:member', pk=pk)


@login_required
def member_photo(request, pk):
    access = _member_access(request, pk)
    if not access.member.photo:
        raise Http404
    response = FileResponse(access.member.photo.open('rb'), content_type='image/jpeg')
    return _private_headers(response)


@login_required
@require_POST
def switch(request):
    """Open a medical profile (or the own one) on medical pages."""
    account = _account(request)
    wanted = request.POST.get('profile', 'self')
    target = request.POST.get('next') or ''
    if wanted == 'self':
        request.session.pop(SESSION_KEY, None)
        log_action(AuditLog.Action.FAMILY_SWITCH, request=request, user=account, to='self')
        messages.info(request, gettext('Your own medical profile is open.'))
    else:
        access = services.access_for(account, wanted)
        if access is None:
            raise Http404
        request.session[SESSION_KEY] = access.member_id
        log_action(AuditLog.Action.FAMILY_SWITCH, request=request, user=account, member=access.member_id)
        messages.info(request, gettext('Medical profile of {full_name} is open.').format(full_name=access.member.full_name))
    if not target.startswith('/app/') or not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        target = reverse('health:overview')
    return redirect(target)


# ---------------------------------------------------------------- access management

@login_required
@require_http_methods(['GET', 'POST'])
def member_access(request, pk):
    access = _member_access(request, pk)
    member = access.member
    account = _account(request)
    is_owner = access.role == Role.OWNER
    share_form = ShareForm(request.POST if request.POST.get('do') == 'invite' else None)
    new_link = None
    if request.method == 'POST':
        do = request.POST.get('do')
        try:
            if do == 'invite' and share_form.is_valid():
                invitation, token = services.invite_to_share(account, member, share_form.cleaned_data['email'],
                                                             share_form.cleaned_data['role'], request=request)
                new_link = request.build_absolute_uri(reverse('family:invite', args=[token]))
                messages.success(request, gettext('Invitation created. Send the link to the person yourself — it is shown '
                                          'only once and expires in 7 days.'))
            elif do == 'export':
                target = get_object_or_404(FamilyAccess, pk=request.POST.get('access') or 0, member=member)
                services.set_export_permission(account, target, request.POST.get('allowed') == '1', request=request)
                messages.success(request, gettext('Export permission changed.'))
                return redirect('family:access', pk=pk)
            elif do in ('revoke', 'role'):
                target = get_object_or_404(FamilyAccess, pk=request.POST.get('access') or 0, member=member)
                if do == 'revoke':
                    services.revoke_access(account, target, request=request)
                    messages.success(request, gettext('Access revoked. It ended immediately.'))
                else:
                    form = RoleForm(request.POST)
                    if not form.is_valid():
                        raise services.FamilyError(gettext('Choose a valid role.'))
                    services.change_role(account, target, form.cleaned_data['role'], request=request)
                    messages.success(request, gettext('Role changed.'))
                if target.grantee_id == account.pk:
                    return redirect('family:dashboard')
                return redirect('family:access', pk=pk)
            elif do == 'cancel':
                invitation = get_object_or_404(FamilyInvitation, pk=request.POST.get('invitation') or 0, member=member)
                services.cancel_invitation(account, invitation, request=request)
                messages.success(request, gettext('Invitation cancelled.'))
                return redirect('family:access', pk=pk)
        except ValidationError as exc:
            _show_errors(share_form, exc)
        except services.FamilyError as exc:
            messages.error(request, str(exc))
    rows = FamilyAccess.objects.filter(member=member).select_related('grantee').order_by('-status', 'role')
    return render(request, 'family/access.html', {
        'member': member, 'access': access, 'is_owner': is_owner, 'rows': rows,
        'can_manage': {r.pk: services.can_manage_access(account, r) for r in rows},
        'share_form': share_form, 'new_link': new_link,
        'invitations': member.invitations.filter(status=FamilyInvitation.Status.PENDING) if is_owner else [],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def invitations(request):
    account = _account(request)
    form = RequestAccessForm(request.POST if request.method == 'POST' else None)
    new_link = None
    if request.method == 'POST':
        if request.POST.get('do') == 'cancel':
            invitation = get_object_or_404(FamilyInvitation, pk=request.POST.get('invitation') or 0, inviter=account)
            try:
                services.cancel_invitation(account, invitation, request=request)
                messages.success(request, gettext('Invitation cancelled.'))
            except services.FamilyError as exc:
                messages.error(request, str(exc))
            return redirect('family:invitations')
        if form.is_valid():
            try:
                invitation, token = services.request_access(account, form.cleaned_data['email'], form.cleaned_data['role'],
                                                            form.cleaned_data['relationship'], request=request)
            except ValidationError as exc:
                _show_errors(form, exc)
            else:
                new_link = request.build_absolute_uri(reverse('family:invite', args=[token]))
                form = RequestAccessForm()
                messages.success(request, gettext('Request created. Send the link to the person yourself — it is shown only '
                                          'once and expires in 7 days.'))
    return render(request, 'family/invitations.html', {
        'form': form, 'new_link': new_link, 'received': services.received_invitations(account),
        'sent': FamilyInvitation.objects.filter(inviter=account).select_related('member')[:50],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def invite(request, token):
    """Review a request, then accept or reject (only the intended recipient)."""
    account = _account(request)
    invitation = services.find_invitation(token)
    try:
        services.check_invitation(invitation, account)
    except services.FamilyError as exc:
        return render(request, 'family/invite.html', {'problem': str(exc)}, status=410 if invitation else 404)
    if request.method == 'POST':
        try:
            if request.POST.get('answer') == 'accept' and request.POST.get('consent') == 'yes':
                member = services.accept_invitation(account, token, request=request)
                if invitation.kind == FamilyInvitation.Kind.SHARE_PROFILE:
                    messages.success(request, gettext('You can now open the medical profile of {full_name}.').format(full_name=member.full_name))
                    return redirect('family:member', pk=member.pk)
                messages.success(request, gettext('{display_name} can now access your health records with the role you approved. You can revoke it at any time.').format(display_name=invitation.inviter.display_name))
                return redirect('family:sharing')
            if request.POST.get('answer') == 'reject':
                services.reject_invitation(account, token, request=request)
                messages.info(request, gettext('Invitation declined. Nothing was shared.'))
                return redirect('family:dashboard')
            messages.error(request, gettext('Tick the consent box to accept.'))
        except services.FamilyError as exc:
            return render(request, 'family/invite.html', {'problem': str(exc)}, status=410)
    return render(request, 'family/invite.html', {'invitation': invitation, 'role_help': ROLE_HELP})


ROLE_HELP = {
    'viewer': gettext_lazy('With this role the medical records can be seen, but nothing can be changed.'),
    'caregiver': gettext_lazy('With this role the records can be seen and medicines, reminder schedules and dose '
                              'records can be managed.'),
    'editor': gettext_lazy('With this role medical records can be seen and changed (not deleted).'),
}


@login_required
@require_http_methods(['GET', 'POST'])
def sharing(request):
    """Who can see MY own records, and the profiles I was given access to."""
    account = _account(request)
    if request.method == 'POST':
        target = get_object_or_404(FamilyAccess, pk=request.POST.get('access') or 0)
        try:
            services.revoke_access(account, target, request=request)
            messages.success(request, gettext('Access ended immediately.'))
        except services.FamilyError as exc:
            messages.error(request, str(exc))
        return redirect('family:sharing')
    return render(request, 'family/sharing.html', {
        'shared': services.shared_with_me_data(account),
        'held': FamilyAccess.objects.filter(grantee=account).exclude(role=Role.OWNER)
                .select_related('member').order_by('-granted_at'),
    })
