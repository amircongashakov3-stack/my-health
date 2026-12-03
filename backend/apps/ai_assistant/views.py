"""AI Health Assistant pages (namespace ``assistant`` — a MEDICAL namespace).

``request.user`` is the open medical profile (own, or a family profile the
Family Health middleware authorised); ``request.account`` is the person who
writes. Conversations are loaded only with ``owner == account`` AND
``profile == open profile`` — anything else is 404.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .services import assistant, context as ctxmod, safety
from .services.claude_client import AIConsentRequired
from django.utils.translation import gettext, gettext_lazy

SUGGESTED = [
    gettext_lazy('When is my next scheduled dose?'),
    gettext_lazy('Which doses did I record today?'),
    gettext_lazy('What medicines are currently in my schedule?'),
    gettext_lazy('Which medication reminders were not recorded this week?'),
    gettext_lazy('Summarize my blood pressure readings.'),
    gettext_lazy('Explain the terms in my latest lab report.'),
    gettext_lazy('Help me prepare questions for my next doctor appointment.'),
    gettext_lazy('Which specialist deals with skin rashes?'),
]


def _account(request):
    return getattr(request, 'account', request.user)


def _can_write(request):
    ctx = getattr(request, 'family_profile', None)
    return ctx is None or ctx.can_write('assistant')


def _conversation(request, pk):
    conv = assistant.get_conversation(_account(request), request.user, pk)
    if conv is None:
        raise Http404
    return conv


def _errors(exc):
    if isinstance(exc, ValidationError):
        return [m for msgs in getattr(exc, 'message_dict', {'': exc.messages}).values() for m in msgs]
    return [str(exc)]


@login_required
def home(request):
    account = _account(request)
    return render(request, 'ai_assistant/home.html', {
        'status': assistant.status(), 'usage': assistant.usage(account),
        'conversations': assistant.conversations(account, request.user)[:50],
        'archived_count': assistant.conversations(account, request.user, archived=True).count(),
        'suggested': SUGGESTED, 'can_write': _can_write(request)})


@login_required
def archived(request):
    account = _account(request)
    return render(request, 'ai_assistant/archived.html', {
        'conversations': assistant.conversations(account, request.user, archived=True)})


@login_required
@require_POST
def new(request):
    try:
        conv = assistant.create_conversation(_account(request), request.user, request.POST.get('title', ''),
                                             request=request)
    except ValidationError as exc:
        for error in _errors(exc):
            messages.error(request, error)
        return redirect('assistant:home')
    question = request.POST.get('question', '')
    if question:
        return _chat_redirect(conv, question)          # pre-fills the box; nothing is sent yet
    return redirect('assistant:chat', pk=conv.pk)


def _chat_redirect(conv, question):
    from urllib.parse import urlencode

    from django.urls import reverse
    return redirect(reverse('assistant:chat', args=[conv.pk]) + '?' + urlencode({'q': question[:300]}))


@login_required
@require_http_methods(['GET', 'POST'])
def chat(request, pk):
    conv = _conversation(request, pk)
    account = _account(request)
    errors, preview, text = [], None, request.GET.get('q', '')
    posted = {}
    if request.method == 'POST':
        text = request.POST.get('content', '')
        posted = request.POST
        try:
            if request.POST.get('do') == 'preview':
                selection = ctxmod.parse_selection(request.POST)
                preview = ctxmod.build(request.user, selection) if not selection.empty else ctxmod.Context()
            else:
                assistant.send_message(conv, account, text, request.POST,
                                       consent=request.POST.get('consent') == 'on',
                                       use_ai=request.POST.get('use_ai', 'on') == 'on', request=request,
                                       response_language=request.POST.get('response_language') or None)
                return redirect('assistant:chat', pk=conv.pk)
        except (ValidationError, ctxmod.ContextError, AIConsentRequired, assistant.AssistantError) as exc:
            errors = _errors(exc)
    conv.refresh_from_db()
    items = [assistant.message_view(m) for m in conv.messages.prefetch_related('context_refs')]
    selected = {
        'lab_reports': {int(x) for x in posted.getlist('lab_reports') if x.isdigit()} if posted else set(),
        'prescriptions': {int(x) for x in posted.getlist('prescriptions') if x.isdigit()} if posted else set(),
        'flags': {k for k in ctxmod.BOOL_KEYS if posted and posted.get(k) == 'on'},
    }
    response = render(request, 'ai_assistant/chat.html', {
        'conv': conv, 'items': items, 'status': assistant.status(), 'usage': assistant.usage(account),
        'available': ctxmod.available(request.user), 'errors': errors, 'preview': preview, 'text': text,
        'selected': selected, 'consent_checked': posted.get('consent') == 'on' if posted else False,
        'conversations': assistant.conversations(account, request.user)[:30], 'can_write': _can_write(request),
        'disclaimer': safety.DISCLAIMER, 'max_length': 2000})
    if errors:
        response.status_code = 400
    return response


@login_required
@require_POST
def rename(request, pk):
    conv = _conversation(request, pk)
    try:
        assistant.rename(conv, request.POST.get('title', ''), request=request)
        messages.success(request, gettext('Conversation renamed.'))
    except ValidationError as exc:
        for error in _errors(exc):
            messages.error(request, error)
    return redirect('assistant:chat', pk=conv.pk)


@login_required
@require_POST
def archive(request, pk):
    conv = _conversation(request, pk)
    archive_it = request.POST.get('do', 'archive') != 'restore'
    assistant.set_archived(conv, archive_it, request=request)
    messages.success(request, gettext('Conversation archived.') if archive_it else gettext('Conversation restored.'))
    return redirect('assistant:home' if archive_it else 'assistant:chat', **({} if archive_it else {'pk': conv.pk}))


@login_required
@require_http_methods(['GET', 'POST'])
def delete(request, pk):
    conv = _conversation(request, pk)
    if request.method == 'POST':
        assistant.delete_conversation(conv, request=request)
        messages.success(request, gettext('Conversation deleted permanently.'))
        return redirect('assistant:home')
    return render(request, 'ai_assistant/delete_confirm.html', {
        'conv': conv, 'message_count': conv.messages.count()})
