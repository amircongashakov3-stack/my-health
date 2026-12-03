"""Собственные Middleware MY HEALTH (подключены в config/settings.py → MIDDLEWARE).

Каждый класс: __init__(get_response) один раз при старте, __call__(request) на каждый запрос.
Код до self.get_response(request) — обработка запроса, после — обработка ответа.
"""

import threading
import time
from collections import deque
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.http import JsonResponse
from django.utils import timezone, translation

_zamok = threading.Lock()
_schetchiki = {'nachalo': time.time(), 'requests': 0, 'client_errors': 0, 'server_errors': 0}
_dlitelnosti = deque(maxlen=1000)


class ProverkaZdorovyaMiddleware:
    """/healthz — процесс жив, /readyz — база доступна. Стоит первым: отвечает без проверки хоста и HTTPS."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path in ('/healthz', '/readyz') and request.method in ('GET', 'HEAD'):
            from apps.core.health import database_ok
            vse_horosho = request.path == '/healthz' or database_ok()
            otvet = JsonResponse({'status': 'ok' if vse_horosho else 'unavailable'}, status=200 if vse_horosho else 503)
            otvet['Cache-Control'] = 'no-store'
            return otvet
        return self.get_response(request)


class MetrikiZaprosovMiddleware:
    """Считает запросы, ошибки и время ответа (без адресов, пользователей и данных)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        nachalo = time.perf_counter()
        status = 500
        try:
            otvet = self.get_response(request)
            status = otvet.status_code
            return otvet
        finally:
            millisekundy = (time.perf_counter() - nachalo) * 1000
            with _zamok:
                _schetchiki['requests'] += 1
                if status >= 500:
                    _schetchiki['server_errors'] += 1
                elif status >= 400:
                    _schetchiki['client_errors'] += 1
                _dlitelnosti.append(millisekundy)


def snimok_metrik():
    with _zamok:
        vremena = sorted(_dlitelnosti)
        dannye = dict(_schetchiki)
    dannye['uptime_seconds'] = int(time.time() - dannye.pop('nachalo'))
    dannye['latency_ms_p50'] = round(vremena[len(vremena) // 2], 1) if vremena else None
    dannye['latency_ms_p95'] = round(vremena[min(len(vremena) - 1, int(len(vremena) * 0.95))], 1) if vremena else None
    dannye['scope'] = 'this worker process'
    return dannye


class ChasovoyPoyasMiddleware:
    """Даты и время показываются в часовом поясе открытого профиля."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        polzovatel = getattr(request, 'user', None)
        poyas = getattr(polzovatel, 'timezone', '') if polzovatel and polzovatel.is_authenticated else ''
        try:
            if poyas:
                timezone.activate(ZoneInfo(poyas))
            else:
                timezone.deactivate()
        except (ZoneInfoNotFoundError, ValueError):
            timezone.deactivate()
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()


class YazykPolzovatelyaMiddleware:
    """Язык интерфейса берётся из настроек человека (request.account), а не открытого семейного профиля."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from apps.core.i18n import account_language
        chelovek = getattr(request, 'account', None) or getattr(request, 'user', None)
        yazyk = account_language(chelovek)
        if yazyk:
            translation.activate(yazyk)
            request.LANGUAGE_CODE = yazyk
        otvet = self.get_response(request)
        if yazyk:
            otvet.headers['Content-Language'] = yazyk
        return otvet
