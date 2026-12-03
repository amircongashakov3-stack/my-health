from django.conf import settings
from django.utils.translation import gettext

from .navigation import sidebar_items


def _active_section(request):
    match = getattr(request, 'resolver_match', None)
    if match is None:
        return None
    if match.view_name == 'core:dashboard':
        return 'overview'
    if match.view_name == 'core:section':
        return match.kwargs.get('section')
    if match.view_name == 'accounts:settings':
        return 'settings'
    if match.namespace == 'health':
        return 'my-health'
    if match.namespace == 'sleep':
        return 'sleep'
    if match.namespace == 'prescriptions':
        return 'prescriptions'
    if match.namespace == 'medicines':
        return 'medicines'
    if match.namespace == 'reminders':
        return 'reminders'
    if match.namespace == 'pharmacies':
        return 'pharmacies'
    if match.namespace == 'reports':
        return 'lab-reports'
    if match.namespace == 'alternatives':
        return 'alternatives'
    if match.namespace == 'family':
        return 'family'
    if match.namespace == 'doctors':
        return 'doctors'
    if match.namespace in ('appointments', 'provider'):
        return 'appointments'
    if match.namespace == 'assistant':
        return 'assistant'
    if match.namespace == 'notifications':
        return 'notifications'
    if match.namespace == 'analytics':
        return 'analytics'
    return None


def site(request):
    context = {
        'SITE_NAME': settings.SITE_NAME,
        'SITE_TAGLINE': gettext('YOUR HEALTH. YOUR CONTROL.') if settings.SITE_TAGLINE == 'YOUR HEALTH. YOUR CONTROL.'
        else settings.SITE_TAGLINE,
        'APP_VERSION': settings.APP_VERSION,
        'HTTP_DEMO': getattr(settings, 'HTTP_DEMO', False),
    }
    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated and request.path.startswith('/app/'):
        context['sidebar'] = sidebar_items(_active_section(request))
        # Stage 15: support for everyone; the administration link only for administrators.
        from django.urls import reverse

        from apps.platform_admin.rbac import is_admin
        context['sidebar'].append({'key': 'support', 'label': gettext('Support'), 'icon': 'mail',
                                   'url': reverse('support:list'), 'active': request.path.startswith('/app/support/')})
        if is_admin(user):
            context['sidebar'].append({'key': 'management', 'label': gettext('Administration'), 'icon': 'shield',
                                       'url': reverse('management:dashboard'), 'active': False})
        # Stage 12: the bell counts the account's notification center (all
        # authorised profiles), not only the open medical profile.
        from apps.notifications.services import unread_count
        context['unread_notifications'] = unread_count(getattr(request, 'account', None) or user)
    return context
