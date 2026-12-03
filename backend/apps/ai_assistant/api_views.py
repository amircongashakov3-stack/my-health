"""AI Health Assistant API (namespace ``assistant_api`` — MEDICAL; send
``X-Profile-Id`` to act in a family member's profile). Session auth + CSRF;
PUT is not allowed; conversations of anyone else are 404. No prompt, provider
body or secret is ever returned."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.paginator import Paginator
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from .services import assistant, context as ctxmod
from .services.claude_client import AIConsentRequired
from django.utils.translation import gettext

PAGE = 50


def _account(request):
    account = getattr(request._request, 'account', None)
    return account if account is not None and getattr(account, 'is_authenticated', False) else request.user


def _err(exc):
    if isinstance(exc, DjangoValidationError):
        return ValidationError(getattr(exc, 'message_dict', {'detail': exc.messages}))
    return ValidationError({'detail': str(exc)})


def conversation_data(c):
    return {'id': c.pk, 'title': c.title, 'archived': c.is_archived, 'created_at': c.created_at,
            'updated_at': c.updated_at}


def _context_arg(request):
    value = request.data.get('context') or {}
    if not isinstance(value, dict):
        raise ValidationError({'context': gettext('Must be an object.')})
    return value


class AssistantViewSet(viewsets.ViewSet):
    """status/ · limits/ · context/ (what can be selected) · context/preview/ POST {context}"""

    permission_classes = [permissions.IsAuthenticated]

    @action(detail=False, methods=['get'])
    def status(self, request):
        return Response(assistant.status())

    @action(detail=False, methods=['get'])
    def limits(self, request):
        return Response(assistant.usage(_account(request)))

    @action(detail=False, methods=['get'])
    def context(self, request):
        return Response({'available': ctxmod.available(request.user),
                         'limits': {'lab_reports': ctxmod.MAX_REPORTS, 'prescriptions': ctxmod.MAX_PRESCRIPTIONS},
                         'note': 'Nothing is sent until you select records and give consent for a message.'})

    @action(detail=False, methods=['post'], url_path='context/preview')
    def preview(self, request):
        try:
            selection = ctxmod.parse_selection(_context_arg(request))
            ctx = ctxmod.build(request.user, selection) if not selection.empty else ctxmod.Context()
        except ctxmod.ContextError as exc:
            raise _err(exc)
        return Response({'records': [{'code': code, 'source_type': s, 'label': label} for s, _, code, label in ctx.refs],
                         'truncated': ctx.truncated})


class ConversationViewSet(viewsets.ViewSet):
    """conversations/ GET (?archived=1), POST {title?} · {id}/ GET, PATCH {title?, archived?}, DELETE ·
    {id}/archive/ · {id}/restore/ · {id}/messages/ GET (?page=), POST {content, context?, consent, use_ai?}"""

    permission_classes = [permissions.IsAuthenticated]

    def _own(self, request, pk):
        conv = assistant.get_conversation(_account(request), request.user, pk)
        if conv is None:
            raise NotFound()
        return conv

    def list(self, request):
        archived = request.query_params.get('archived') in ('1', 'true')
        items = assistant.conversations(_account(request), request.user, archived=archived)
        return Response({'count': items.count(), 'results': [conversation_data(c) for c in items[:200]]})

    def create(self, request):
        try:
            conv = assistant.create_conversation(_account(request), request.user,
                                                 str(request.data.get('title') or ''), request=request._request)
        except DjangoValidationError as exc:
            raise _err(exc)
        return Response(conversation_data(conv), status=status.HTTP_201_CREATED)

    def retrieve(self, request, pk=None):
        conv = self._own(request, pk)
        return Response({**conversation_data(conv),
                         'messages': assistant.json_safe([assistant.message_view(m) for m in
                                                          conv.messages.prefetch_related('context_refs')
                                                          .order_by('-created_at', '-id')[:PAGE]][::-1])})

    def partial_update(self, request, pk=None):
        conv = self._own(request, pk)
        unknown = set(request.data) - {'title', 'archived'}
        if unknown:
            raise ValidationError({'detail': gettext('These fields cannot be changed: {join}.').format(join=", ".join(sorted(unknown)))})
        try:
            if 'title' in request.data:
                assistant.rename(conv, str(request.data.get('title') or ''), request=request._request)
            if 'archived' in request.data:
                if not isinstance(request.data['archived'], bool):
                    raise ValidationError({'archived': gettext('Must be true or false.')})
                assistant.set_archived(conv, request.data['archived'], request=request._request)
        except DjangoValidationError as exc:
            raise _err(exc)
        return Response(conversation_data(conv))

    def destroy(self, request, pk=None):
        assistant.delete_conversation(self._own(request, pk), request=request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def archive(self, request, pk=None):
        return Response(conversation_data(assistant.set_archived(self._own(request, pk), True,
                                                                 request=request._request)))

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        return Response(conversation_data(assistant.set_archived(self._own(request, pk), False,
                                                                 request=request._request)))

    @action(detail=True, methods=['get', 'post'])
    def messages(self, request, pk=None):
        conv = self._own(request, pk)
        if request.method == 'GET':
            paginator = Paginator(conv.messages.prefetch_related('context_refs').order_by('created_at', 'id'), PAGE)
            try:
                number = int(request.query_params.get('page', 1))
            except ValueError:
                raise ValidationError({'page': gettext('Must be a number.')})
            if number < 1 or (paginator.count and number > paginator.num_pages):
                raise NotFound('No such page.')
            page = paginator.get_page(number)
            return Response({'count': paginator.count, 'page': page.number, 'pages': paginator.num_pages,
                             'results': assistant.json_safe([assistant.message_view(m) for m in page.object_list])})
        consent = request.data.get('consent', False)
        use_ai = request.data.get('use_ai', True)
        if not isinstance(consent, bool) or not isinstance(use_ai, bool):
            raise ValidationError({'detail': gettext('consent and use_ai must be true or false.')})
        content = request.data.get('content')
        if not isinstance(content, str):
            raise ValidationError({'content': gettext('Write a question.')})
        try:
            created = assistant.send_message(conv, _account(request), content, _context_arg(request),
                                             consent=consent, use_ai=use_ai, request=request._request,
                                             response_language=request.data.get('response_language'))
        except AIConsentRequired as exc:
            return Response({'detail': str(exc), 'consent_required': True}, status=status.HTTP_400_BAD_REQUEST)
        except assistant.RateLimited as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except (DjangoValidationError, ctxmod.ContextError, assistant.AssistantError) as exc:
            raise _err(exc)
        return Response({'messages': assistant.json_safe([assistant.message_view(m) for m in created])},
                        status=status.HTTP_201_CREATED)
