"""Delivery channels (modular).

* in-app — always on; the notification itself is the delivery (no row needed).
* e-mail — Django's e-mail infrastructure. OFF unless the server sets
  ``NOTIFICATIONS_EMAIL_ENABLED=True`` (and a real ``EMAIL_BACKEND``) AND the
  user turns e-mail on for a category. Development uses the console backend,
  tests the in-memory backend. The text is the privacy-safe preview unless the
  user allowed details in external messages.
* push — interface only, for the future Flutter app (FCM/APNs). Not
  available: deliveries are recorded as skipped ("not configured"). Nothing
  claims that mobile push works.
"""

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy


class DeliveryError(Exception):
    def __init__(self, category, retry=True):
        super().__init__(category)
        self.category = category
        self.retry = retry


class Channel:
    name = ''
    label = ''

    def available(self):
        return False

    def send(self, notification, recipient, show_details):
        raise DeliveryError('not_configured', retry=False)

    def describe(self):
        return {'channel': self.name, 'label': self.label, 'available': self.available()}


class EmailChannel(Channel):
    name, label = 'email', 'E-mail'

    def available(self):
        return bool(getattr(settings, 'NOTIFICATIONS_EMAIL_ENABLED', False))

    def send(self, notification, recipient, show_details):
        if not self.available():
            raise DeliveryError('not_configured', retry=False)
        if not recipient.email or recipient.is_family_profile:
            raise DeliveryError('no_address', retry=False)
        subject = notification.title if show_details else notification.preview_title
        text = notification.body if show_details else notification.preview_body
        base = getattr(settings, 'NOTIFICATIONS_SITE_URL', '').rstrip('/')
        link = f'{base}{reverse("notifications:open", args=[notification.pk])}' if base else ''
        from apps.core.i18n import override_for
        with override_for(recipient):         # Stage 14: the recipient's interface language
            body = '\n\n'.join(str(part) for part in (
                text, gettext('Open MY HEALTH to see the details.') + (f'\n{link}' if link else ''),
                gettext('MY HEALTH notifications are not an emergency service. In an emergency contact your local '
                        'emergency medical services.'),
                gettext('You can change e-mail notifications in MY HEALTH → Notifications → Settings.'))
                if part)
            subject_line = gettext('MY HEALTH: {subject}').format(subject=subject)
        try:
            send_mail(subject_line, body, settings.DEFAULT_FROM_EMAIL, [recipient.email],
                      fail_silently=False)
        except Exception as exc:                    # SMTP / backend errors — no content logged
            raise DeliveryError('transport') from exc


class PushChannel(Channel):
    """Placeholder for FCM/APNs (Flutter). ``available()`` stays False until a
    provider adapter and device registration exist and are tested."""
    name, label = 'push', gettext_lazy('Push (mobile app — not available yet)')


CHANNELS = {'email': EmailChannel(), 'push': PushChannel()}


def availability():
    return [{'channel': 'in_app', 'label': gettext('In the app'), 'available': True}] + [
        c.describe() for c in CHANNELS.values()]
