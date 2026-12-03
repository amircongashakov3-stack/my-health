"""Stage 16 — browser security headers and private caching.

* Content-Security-Policy: only this site's scripts plus the Leaflet files (pinned with SRI) from
  unpkg.com and the configured map-tile host. No inline scripts exist in templates; inline
  ``style`` attributes are used for chart bars/progress widths, hence ``style-src 'unsafe-inline'``
  (documented exception). Views that set their own CSP (private document previews) keep it.
* Permissions-Policy: geolocation only for this site (Pharmacy Finder asks on button press);
  camera, microphone, payment, USB etc. disabled.
* Signed-in pages and all API responses are ``Cache-Control: private, no-store`` so medical pages
  are never kept by shared caches.
"""

import urllib.parse

from django.conf import settings
from django.utils.cache import patch_cache_control


def _tile_origin():
    parsed = urllib.parse.urlparse(settings.MAP_TILE_URL.replace('{s}', 'a'))
    host = parsed.netloc.replace('{s}.', '*.')
    return f'{parsed.scheme}://{host}' if parsed.scheme and host else ''


def build_csp():
    tiles = _tile_origin()
    return '; '.join([
        "default-src 'self'",
        "script-src 'self' https://unpkg.com",
        "style-src 'self' 'unsafe-inline' https://unpkg.com",
        f"img-src 'self' data: blob: https://unpkg.com {tiles}".strip(),
        "font-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


PERMISSIONS_POLICY = ('geolocation=(self), camera=(), microphone=(), payment=(), usb=(), magnetometer=(), '
                      'gyroscope=(), accelerometer=(), interest-cohort=()')


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.csp = build_csp()

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', self.csp)
        response.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
        user = getattr(request, 'user', None)
        private = request.path.startswith('/api/') or (user is not None and user.is_authenticated)
        if private and not request.path.startswith('/static/') and 'Cache-Control' not in response:
            patch_cache_control(response, private=True, no_store=True)
        return response
