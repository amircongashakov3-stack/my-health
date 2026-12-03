from django.utils.translation import gettext_lazy

from . import services

OPEN_LINKS = [('/app/my-health/', gettext_lazy('My Health')), ('/app/medicines/', gettext_lazy('Medicines')),
              ('/app/reminders/', gettext_lazy('Reminders')), ('/app/prescriptions/', gettext_lazy('Prescriptions')),
              ('/app/lab-reports/', gettext_lazy('Lab reports'))]


def family(request):
    """Whose medical profile is open, and the profiles the account may switch to."""
    account = getattr(request, 'account', None)
    if account is None or not getattr(account, 'is_authenticated', False) or not request.path.startswith('/app/'):
        return {}
    return {
        'account': account,
        'acting_profile': getattr(request, 'family_profile', None),
        'session_profile_id': request.session.get('family_profile_id'),
        'profile_choices': services.accessible(account),
        'OPEN_LINKS': OPEN_LINKS,
    }
