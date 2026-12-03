"""User side of support tickets (/app/support/). A user sees only their own tickets and never
internal staff notes. Medical records are never attached automatically."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from . import services
from .models import SupportTicket


def _account(request):
    return getattr(request, 'account', None) or request.user


def _errors(exc):
    return '; '.join(m for msgs in getattr(exc, 'message_dict', {'': exc.messages}).values() for m in msgs)


@login_required
def support_list(request):
    account = _account(request)
    if request.method == 'POST':
        try:
            ticket = services.create_ticket(account, request.POST.get('category'), request.POST.get('subject'),
                                            request.POST.get('message'), request=request)
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, _errors(exc) if isinstance(exc, ValidationError) else str(exc))
        except services.AdminError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, gettext('Your request %(ref)s was sent.') % {'ref': ticket.reference})
            return redirect('support:detail', reference=ticket.reference)
    tickets = SupportTicket.objects.filter(requester=account)
    return render(request, 'platform_admin/support/list.html', {
        'tickets': tickets, 'categories': SupportTicket.Category.choices, 'enabled': services.flag_enabled('support_tickets'),
        'post': request.POST if request.method == 'POST' else None})


@login_required
def support_detail(request, reference):
    account = _account(request)
    ticket = get_object_or_404(SupportTicket, reference=reference)
    if ticket.requester_id != account.pk:       # no existence leak across accounts
        raise Http404
    if request.method == 'POST':
        try:
            services.reply(account, ticket, request.POST.get('body'), request=request)
        except (ValidationError, PermissionDenied, services.AdminError) as exc:
            messages.error(request, _errors(exc) if isinstance(exc, ValidationError) else str(exc))
        else:
            messages.success(request, gettext('Your reply was sent.'))
        return redirect('support:detail', reference=reference)
    return render(request, 'platform_admin/support/detail.html', {
        'ticket': ticket, 'replies': ticket.messages.filter(is_internal=False).select_related('author')})


@login_required
@require_POST
def report_directory(request):
    from django.utils.http import url_has_allowed_host_and_scheme
    try:
        services.report_directory(_account(request), request.POST.get('target_type'), request.POST.get('target_id') or 0,
                                  request.POST.get('reason'), request=request)
    except (ValidationError, ValueError, services.AdminError) as exc:
        messages.error(request, _errors(exc) if isinstance(exc, ValidationError) else gettext('The report was not sent.'))
    else:
        messages.success(request, gettext('Thank you. The team will check this information.'))
    target = request.POST.get('next') or '/app/'
    if not url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        target = '/app/'
    return redirect(target)
