"""Sidebar navigation for the signed-in area.

Sections without a finished module point to an honest "Coming soon"
page. Stage numbers are not shown because the roadmap order can change.
"""

from django.urls import reverse
from django.utils.translation import gettext_lazy

SECTIONS = [
    {'key': 'overview', 'label': gettext_lazy('Overview'), 'icon': 'grid', 'url_name': 'core:dashboard'},
    {'key': 'my-health', 'label': gettext_lazy('My Health'), 'icon': 'pulse', 'url_name': 'health:overview'},
    {'key': 'sleep', 'label': gettext_lazy('Sleep & Recovery'), 'icon': 'moon-stars', 'url_name': 'sleep:dashboard'},
    {'key': 'prescriptions', 'label': gettext_lazy('Prescriptions'), 'icon': 'scan',
     'url_name': 'prescriptions:list'},
    {'key': 'medicines', 'label': gettext_lazy('Medicines'), 'icon': 'pill', 'url_name': 'medicines:list'},
    {'key': 'pharmacies', 'label': gettext_lazy('Pharmacy Finder'), 'icon': 'pin', 'url_name': 'pharmacies:index'},
    {'key': 'alternatives', 'label': gettext_lazy('Medicine Alternatives'), 'icon': 'swap', 'url_name': 'alternatives:dashboard'},
    {'key': 'reminders', 'label': gettext_lazy('Reminders'), 'icon': 'bell', 'url_name': 'reminders:today'},
    {'key': 'lab-reports', 'label': gettext_lazy('Lab Reports'), 'icon': 'flask', 'url_name': 'reports:list'},
    {'key': 'doctors', 'label': gettext_lazy('Doctors & Clinics'), 'icon': 'heart', 'url_name': 'doctors:list'},
    {'key': 'appointments', 'label': gettext_lazy('Appointments'), 'icon': 'clock', 'url_name': 'appointments:list'},
    {'key': 'analytics', 'label': gettext_lazy('Health Analytics'), 'icon': 'gauge', 'url_name': 'analytics:dashboard'},
    {'key': 'assistant', 'label': gettext_lazy('AI Assistant'), 'icon': 'chat', 'url_name': 'assistant:home'},
    {'key': 'family', 'label': gettext_lazy('Family Health'), 'icon': 'family', 'url_name': 'family:dashboard'},
    {'key': 'emergency', 'label': gettext_lazy('Emergency Card'), 'icon': 'shield', 'stage': 7,
     'summary': gettext_lazy('Allergies, key medical information and emergency contacts behind '
                'protected QR access.')},
    {'key': 'settings', 'label': gettext_lazy('Settings'), 'icon': 'gear', 'url_name': 'accounts:settings'},
]

PLACEHOLDER_KEYS = {s['key'] for s in SECTIONS if 'url_name' not in s}


def get_section(key):
    return next((s for s in SECTIONS if s['key'] == key), None)


def sidebar_items(active_key):
    items = []
    for section in SECTIONS:
        url = (reverse(section['url_name']) if 'url_name' in section
               else reverse('core:section', args=[section['key']]))
        items.append({**section, 'url': url, 'active': section['key'] == active_key})
    return items
