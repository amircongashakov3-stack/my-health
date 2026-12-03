"""Schedules, reminders and notifications API (owner-checked everywhere)."""

import datetime

from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import services
from .models import DoseEvent, Notification, Schedule
from .serializers import DoseSerializer, NotificationSerializer, ScheduleSerializer
from .views import MISSED_DOSE_NOTE
from django.utils.translation import gettext



def _actor(request):
    """The person recording a dose: the signed-in account (also when acting in a
    family member's profile)."""
    account = getattr(request._request, 'account', None)
    if account is not None and getattr(account, 'is_authenticated', False):
        return account
    return request.user

class ScheduleViewSet(viewsets.ModelViewSet):
    """/api/v1/schedules/?medication=<id>"""

    serializer_class = ScheduleSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = Schedule.objects.filter(medication__user=self.request.user).select_related('medication')
        medication = self.request.query_params.get('medication')
        if medication:
            if not medication.isdigit():
                raise ValidationError({'medication': gettext('Must be a medication id.')})
            qs = qs.filter(medication_id=int(medication))
        return qs

    def _after_change(self, schedule, change):
        log_action(AuditLog.Action.SCHEDULE_UPDATE, request=self.request,
                   medication_id=schedule.medication_id, schedule_id=schedule.pk, change=change)
        services.ensure_doses(self.request.user)

    def perform_create(self, serializer):
        self._after_change(serializer.save(), 'added')

    def perform_update(self, serializer):
        self._after_change(serializer.save(), 'edited')

    def perform_destroy(self, instance):
        now = timezone.now()
        instance.doses.filter(status=DoseEvent.Status.PENDING, snooze_count=0,
                              scheduled_for__gt=now).delete()
        log_action(AuditLog.Action.SCHEDULE_UPDATE, request=self.request,
                   medication_id=instance.medication_id, schedule_id=instance.pk, change='deleted')
        instance.delete()


class TodayAPIView(APIView):
    """GET /api/v1/reminders/today/"""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        overview = services.today_overview(request.user)
        return Response({
            'date': overview['today'],
            'timezone': request.user.timezone,
            'counts': overview['counts'],
            'next_dose': DoseSerializer(overview['next_dose']).data if overview['next_dose'] else None,
            'doses': DoseSerializer(overview['doses'], many=True).data,
            'missed_dose_note': MISSED_DOSE_NOTE,
        })


class DoseViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """/api/v1/reminders/{id}/ plus history/, {id}/taken|skipped|snooze|undo/"""

    serializer_class = DoseSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return DoseEvent.objects.filter(user=self.request.user).select_related('medication')

    @action(detail=False, methods=['get'])
    def history(self, request):
        services.ensure_doses(request.user)
        qs = self.get_queryset().filter(scheduled_for__lte=timezone.now()).order_by('-scheduled_for')
        params = request.query_params
        if params.get('medication'):
            if not params['medication'].isdigit():
                raise ValidationError({'medication': gettext('Must be a medication id.')})
            qs = qs.filter(medication_id=int(params['medication']))
        wanted = params.get('status')
        if wanted:
            mapping = {'taken': 'taken', 'skipped': 'skipped', 'not_recorded': 'pending'}
            if wanted not in mapping:
                raise ValidationError({'status': gettext('Use taken, skipped or not_recorded.')})
            qs = qs.filter(status=mapping[wanted])
        for name, lookup in (('from', 'local_date__gte'), ('to', 'local_date__lte')):
            if params.get(name):
                day = parse_date(params[name])
                if day is None:
                    raise ValidationError({name: gettext('Use the format YYYY-MM-DD.')})
                qs = qs.filter(**{lookup: day})
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def _act(self, request, pk, fn):
        dose = self.get_object()  # 404 unless it belongs to the user
        try:
            result = fn(dose)
        except services.DoseActionError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        dose.refresh_from_db()
        return Response({'dose': self.get_serializer(dose).data, **result})

    @action(detail=True, methods=['post'])
    def taken(self, request, pk=None):
        def run(dose):
            changed, shortfall = services.mark_taken(dose, actor=_actor(request))
            return {'changed': changed,
                    'stock_warning': 'Recorded stock was lower than this dose.' if shortfall else None}
        return self._act(request, pk, run)

    @action(detail=True, methods=['post'])
    def skipped(self, request, pk=None):
        actor = _actor(request)
        return self._act(request, pk, lambda dose: {'changed': services.mark_skipped(dose, actor=actor),
                                                    'note': MISSED_DOSE_NOTE})

    @action(detail=True, methods=['post'])
    def snooze(self, request, pk=None):
        minutes = request.data.get('minutes')
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            raise ValidationError({'minutes': gettext('Use one of {list}.').format(list=list(services.SNOOZE_CHOICES))})
        return self._act(request, pk, lambda dose: {'changed': bool(services.snooze(dose, minutes))})

    @action(detail=True, methods=['post'])
    def undo(self, request, pk=None):
        return self._act(request, pk, lambda dose: {'changed': services.undo(dose)})


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """/api/v1/notifications/ (``?unread=1``), poll/, {id}/read/, {id}/shown/.

    In-app only. ``poll`` is what an open MY HEALTH page calls to show browser
    notifications; there is no background push delivery."""

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = Notification.objects.filter(user=self.request.user)
        if self.request.query_params.get('unread') in ('1', 'true'):
            qs = qs.filter(read_at__isnull=True)
        return qs

    def _own(self, pk):
        try:
            return Notification.objects.get(pk=pk, user=self.request.user)
        except (Notification.DoesNotExist, ValueError):
            raise NotFound()

    @action(detail=False, methods=['get'])
    def poll(self, request):
        services.collect_notifications(request.user)
        from apps.notifications.services import browser_preview, details_allowed
        details = details_allowed(getattr(request._request, 'account', None) or request.user)
        since = timezone.now() - datetime.timedelta(hours=12)
        fresh = Notification.objects.filter(user=request.user, read_at__isnull=True,
                                            browser_shown_at__isnull=True, created_at__gte=since)[:10]
        return Response({
            'unread_count': Notification.objects.filter(user=request.user, read_at__isnull=True).count(),
            # Stage 13: browser pop-ups (also visible on a locked screen) are generic unless the
            # user opted in to details outside the app (notification settings).
            'to_show': [browser_preview(item, details) for item in NotificationSerializer(fresh, many=True).data],
            'preview': 'detailed' if details else 'generic',
            'delivery': 'in_app_only',
        })

    @action(detail=True, methods=['post'])
    def read(self, request, pk=None):
        item = self._own(pk)
        if item.read_at is None:
            item.read_at = timezone.now()
            item.save(update_fields=['read_at'])
            from apps.notifications.services import sync_legacy_read  # Stage 12
            sync_legacy_read([item.pk])
        return Response(NotificationSerializer(item).data)

    @action(detail=True, methods=['post'])
    def shown(self, request, pk=None):
        """Mark as shown by the browser so other tabs/refreshes don't repeat it."""
        updated = Notification.objects.filter(pk=pk, user=request.user, browser_shown_at__isnull=True) \
            .update(browser_shown_at=timezone.now())
        if not updated and not Notification.objects.filter(pk=pk, user=request.user).exists():
            raise NotFound()
        return Response({'shown': bool(updated)})
