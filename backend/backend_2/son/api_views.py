"""Sleep & Recovery API (/api/v1/sleep/, namespace ``sleep_api`` — MEDICAL).

Every queryset is limited to ``request.user`` (the open medical profile; ``X-Profile-ID`` selects a
family profile and is authorised by the Family Health middleware). Other profiles' records are 404.
PUT is not offered (PATCH only).
"""

import datetime

from django.utils.dateparse import parse_date
from django.utils.translation import gettext
from rest_framework import generics, mixins, permissions, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.analytics import period as periods

from . import rekomendacii as rek
from . import servisy
from .models import ZapisSna
from .serializers import SerializatorPlanaSna, SerializatorZapisiSna, dannye_rekomendacii


class RekomendaciyaAPI(APIView):
    """GET /api/v1/sleep/recommendation/ — age, recommendation, planning target, schedule, guidance."""

    def get(self, request):
        return Response(dannye_rekomendacii(request.user))


def _period_iz_zaprosa(request):
    try:
        return periods.parse(request.query_params, request.user)
    except periods.PeriodError as exc:
        raise ValidationError({'period': str(exc)})


def _statistika_v_json(data):
    out = {k: v for k, v in data.items() if k not in ('days', 'start', 'end')}
    out.update(start=data['start'].isoformat(), end=data['end'].isoformat(),
               days=[{'date': d['date'].isoformat(), 'recorded_minutes': d['minutes'], 'status': d['class'],
                      'quality': d['quality'], 'naps': d['naps']} for d in data['days']])
    return out


class SvodkaAPI(APIView):
    """GET /api/v1/sleep/summary/ — the dashboard: recommendation + last 30 days."""

    def get(self, request):
        today = rek.segodnya(request.user)
        stats = servisy.statistika(request.user, today - datetime.timedelta(days=29), today)
        data = dannye_rekomendacii(request.user)
        data['last_30_days'] = {k: v for k, v in _statistika_v_json(stats).items() if k != 'days'}
        return Response(data)


class StatistikaAPI(APIView):
    """GET /api/v1/sleep/analytics/?period=7d|30d|90d|6m|12m|custom&start=&end="""

    def get(self, request):
        period = _period_iz_zaprosa(request)
        data = servisy.statistika(request.user, period.start, period.end)
        return Response({'period': period.as_dict(), 'stats': _statistika_v_json(data),
                         'note': gettext('Recorded sleep only; days without records are not counted as zero.')})


class NastroykiSnaAPI(generics.RetrieveUpdateAPIView):
    """GET / PATCH /api/v1/sleep/preferences/ — schedule, planning target and reminder switches."""

    serializer_class = SerializatorPlanaSna
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_object(self):
        return servisy.poluchit_plan(self.request.user)

    def perform_update(self, serializer):
        plan = serializer.save(user=self.request.user)
        servisy.sohranit_plan(self.request.user, plan, zapros=self.request, changed=serializer.validated_data.keys())


class ZapisiSnaViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin,
                         mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """/api/v1/sleep/records/ — filters ``from`` / ``to`` (YYYY-MM-DD, attributed day). Paginated."""

    serializer_class = SerializatorZapisiSna
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = ZapisSna.objects.filter(user=self.request.user)
        for name, lookup in (('from', 'local_date__gte'), ('to', 'local_date__lte')):
            raw = self.request.query_params.get(name)
            if raw:
                day = parse_date(raw)
                if day is None:
                    raise ValidationError({name: gettext('Use the format YYYY-MM-DD.')})
                qs = qs.filter(**{lookup: day})
        return qs

    def perform_destroy(self, instance):
        servisy.udalit_zapis(self.request.user, instance, zapros=self.request)
