"""Notification center API (``/api/v1/notification-center/``). Session auth +
CSRF; PUT not allowed; anything not visible to the account is 404. Stage 5's
``/api/v1/notifications/`` (medication only) is unchanged."""

from django.core.paginator import Paginator
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from . import channels, scheduler, services
from .models import Category, Notification
from .views import SettingsForm, filtered
from django.utils.translation import gettext

PAGE = 20
SETTING_FIELDS = list(SettingsForm.Meta.fields)


def _account(request):
    account = getattr(request._request, 'account', None)
    return account if account is not None and getattr(account, 'is_authenticated', False) else request.user


class NotificationCenterViewSet(viewsets.ViewSet):
    """list (?category=&status=unread|read|all&page=) · {id}/ · unread-count/ · {id}/read/ · {id}/unread/ ·
    {id}/dismiss/ · read-all/ · preferences/ (GET, PATCH) · channels/"""

    permission_classes = [permissions.IsAuthenticated]

    def _own(self, request, pk):
        item = Notification.objects.select_related('profile').filter(pk=pk).first() if str(pk).isdigit() else None
        if item is None or item.cancelled_at or not services.can_view(item, _account(request)):
            raise NotFound()
        return item

    def list(self, request):
        account = _account(request)
        if request.query_params.get('category') and request.query_params['category'] not in Category.values:
            raise ValidationError({'category': gettext('Unknown category.')})
        qs, _, _ = filtered(account, request.query_params)
        paginator = Paginator(qs, PAGE)
        try:
            number = int(request.query_params.get('page', 1))
        except ValueError:
            raise ValidationError({'page': gettext('Must be a number.')})
        if number < 1 or (paginator.count and number > paginator.num_pages):
            raise NotFound('No such page.')
        page = paginator.get_page(number)
        return Response({'count': paginator.count, 'page': page.number, 'pages': paginator.num_pages,
                         'unread': services.unread_count(account),
                         'results': [services.serialize(n, account) for n in page.object_list]})

    def retrieve(self, request, pk=None):
        return Response(services.serialize(self._own(request, pk), _account(request)))

    @action(detail=False, methods=['get'], url_path='unread-count')
    def unread_count(self, request):
        account = _account(request)
        if request.query_params.get('refresh') == '1':
            scheduler.produce_for_account(account)
        return Response({'unread': services.unread_count(account)})

    @action(detail=True, methods=['post'])
    def read(self, request, pk=None):
        item = self._own(request, pk)
        services.mark_read(item, True)
        return Response(services.serialize(item, _account(request)))

    @action(detail=True, methods=['post'])
    def unread(self, request, pk=None):
        item = self._own(request, pk)
        services.mark_read(item, False)
        return Response(services.serialize(item, _account(request)))

    @action(detail=True, methods=['post'])
    def dismiss(self, request, pk=None):
        services.dismiss(self._own(request, pk))
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['post'], url_path='read-all')
    def read_all(self, request):
        category = request.data.get('category') or None
        if category is not None and category not in Category.values:
            raise ValidationError({'category': gettext('Unknown category.')})
        return Response({'marked': services.mark_all_read(_account(request), category)})

    @action(detail=False, methods=['get', 'patch'])
    def preferences(self, request):
        account = _account(request)
        prefs = services.get_settings(account)
        if request.method == 'PATCH':
            unknown = set(request.data) - {'categories', 'settings'}
            if unknown:
                raise ValidationError({'detail': gettext('Unknown fields: {join}.').format(join=", ".join(sorted(unknown)))})
            rows = request.data.get('categories', [])
            if not isinstance(rows, list):
                raise ValidationError({'categories': gettext('Must be a list.')})
            for row in rows:
                if not isinstance(row, dict) or set(row) - {'category', 'in_app', 'email', 'push'} or \
                        any(not isinstance(row.get(k), bool) for k in ('in_app', 'email', 'push') if k in row):
                    raise ValidationError({'categories': gettext('Each item: {category, in_app?, email?, push?} with booleans.')})
                try:
                    services.set_preference(account, row.get('category'), in_app=row.get('in_app'),
                                            email=row.get('email'), push=row.get('push'))
                except services.NotificationError as exc:
                    raise ValidationError({'categories': str(exc)})
            values = request.data.get('settings')
            if values is not None:
                if not isinstance(values, dict) or set(values) - set(SETTING_FIELDS):
                    raise ValidationError({'settings': gettext('Allowed fields: {join}.').format(join=", ".join(SETTING_FIELDS))})
                current = {f: getattr(prefs, f) for f in SETTING_FIELDS}
                current.update(values)
                for key in ('quiet_start', 'quiet_end'):
                    if current[key] is not None and not isinstance(current[key], str):
                        current[key] = current[key].strftime('%H:%M')
                form = SettingsForm({k: v for k, v in current.items() if v is not None and v is not False},
                                    instance=prefs)
                if not form.is_valid():
                    raise ValidationError(form.errors)
                form.save()
            prefs.refresh_from_db()
        return Response({'categories': services.preferences_table(account),
                         'settings': {f: getattr(prefs, f) for f in SETTING_FIELDS},
                         'channels': channels.availability()})

    @action(detail=False, methods=['get'])
    def channels(self, request):
        return Response({'channels': channels.availability(),
                         'note': 'In-app notifications are not an emergency service. Push is not available yet.'})
