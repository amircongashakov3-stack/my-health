from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.i18n import JavaScriptCatalog

from apps.core.views import set_language

urlpatterns = [
    # Stage 14: language switch (POST, validated) and the JavaScript translation catalog.
    path('i18n/setlang/', set_language, name='set_language'),
    path('jsi18n/', JavaScriptCatalog.as_view(domain='djangojs'), name='javascript-catalog'),
    # accounts and health first: their /app/... pages must win over the
    # generic /app/<section>/ placeholder route in core.
    path('', include('apps.accounts.urls')),
    path('', include('apps.health.urls')),
    path('', include('backend_2.son.urls')),
    path('', include('apps.prescriptions.urls')),
    path('', include('apps.medicines.urls')),
    path('', include('apps.reminders.urls')),
    path('', include('apps.pharmacies.urls')),
    path('', include('apps.reports.urls')),
    path('', include('apps.alternatives.urls')),
    path('', include('apps.family.urls')),
    path('', include('apps.doctors.urls_directory')),
    path('', include('apps.doctors.urls_patient')),
    path('', include('apps.doctors.urls_provider')),
    path('', include('apps.ai_assistant.urls')),
    path('', include('apps.notifications.urls')),
    path('', include('apps.analytics.urls')),
    path('', include('apps.platform_admin.urls')),
    path('', include('apps.platform_admin.support_urls')),
    path('', include('apps.core.urls')),
    path('api/v1/', include('apps.core.api_urls')),
    path('api/v1/accounts/', include('apps.accounts.api_urls')),
    path('api/v1/health/', include('apps.health.api_urls')),
    path('api/v1/sleep/', include('backend_2.son.api_urls')),
    path('api/v1/prescriptions/', include('apps.prescriptions.api_urls')),
    path('api/v1/', include('apps.reminders.api_urls')),
    path('api/v1/', include('apps.pharmacies.api_urls')),
    path('api/v1/', include('apps.reports.api_urls')),
    path('api/v1/', include('apps.alternatives.api_urls')),
    path('api/v1/family/', include('apps.family.api_urls')),
    path('api/v1/', include('apps.doctors.api_directory')),
    path('api/v1/', include('apps.doctors.api_patient')),
    path('api/v1/provider/', include('apps.doctors.api_provider')),
    path('api/v1/assistant/', include('apps.ai_assistant.api_urls')),
    path('api/v1/', include('apps.notifications.api_urls')),
    path('api/v1/analytics/', include('apps.analytics.api_urls')),
    path('api/v1/management/', include('apps.platform_admin.api_urls')),
    path('api/v1/support/', include('apps.platform_admin.support_api_urls')),
    path('admin/', admin.site.urls),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif settings.HTTP_DEMO:
    # shortcut: Django serves static/media itself on the HTTP demo server; behind nginx (deploy/) it does not.
    from django.urls import re_path
    from django.views.static import serve
    urlpatterns += [
        re_path(r'^static/(?P<path>.*)$', serve, {'document_root': settings.STATIC_ROOT}),
        re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
    ]

handler404 = 'apps.core.views.page_not_found'
