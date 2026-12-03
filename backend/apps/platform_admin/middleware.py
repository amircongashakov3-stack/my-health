from django.http import JsonResponse
from django.shortcuts import render

from . import services

PREFIXES = tuple(p for prefixes, _ in services.FLAGS.values() for p in prefixes)


class FeatureFlagMiddleware:
    """Disabled optional modules answer 503 on the web AND the API (same rule for both).
    Only paths of the allow-listed modules are affected; data is never deleted."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(PREFIXES):
            key = services.disabled_flag_for_path(request.path)
            if key:
                label = services.FLAGS[key][1]
                if request.path.startswith('/api/'):
                    return JsonResponse({'detail': 'This module is temporarily unavailable.', 'code': 'feature_disabled',
                                         'feature': key}, status=503)
                return render(request, 'platform_admin/feature_disabled.html', {'feature': label}, status=503)
        return self.get_response(request)
