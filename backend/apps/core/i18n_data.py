"""Stage 14 — translatable DISPLAY labels for reference data stored in English.

The database and the API keep the stored English names (stable values); the
interface shows ``gettext(name)`` through ``Country.label``, ``City.label`` and
``Specialty.label``. This module only lists the names so that ``i18n_build``
extracts them. Add a name here when new reference data is seeded.
Also lists Django's built-in password-validator texts, which Django's own Tajik
catalog does not translate.
"""

from django.utils.translation import gettext_noop, ngettext_lazy

COUNTRIES = [
    gettext_noop('Germany'),
    gettext_noop('Kazakhstan'),
    gettext_noop('Kyrgyzstan'),
    gettext_noop('Russia'),
    gettext_noop('Tajikistan'),
    gettext_noop('Turkey'),
    gettext_noop('United Arab Emirates'),
    gettext_noop('United Kingdom'),
    gettext_noop('United States'),
    gettext_noop('Uzbekistan'),
]

CITIES = [
    gettext_noop('Abu Dhabi'),
    gettext_noop('Almaty'),
    gettext_noop('Andijan'),
    gettext_noop('Ankara'),
    gettext_noop('Antalya'),
    gettext_noop('Astana'),
    gettext_noop('Berlin'),
    gettext_noop('Birmingham'),
    gettext_noop('Bishkek'),
    gettext_noop('Bokhtar'),
    gettext_noop('Bukhara'),
    gettext_noop('Chicago'),
    gettext_noop('Dubai'),
    gettext_noop('Dushanbe'),
    gettext_noop('Edinburgh'),
    gettext_noop('Fergana'),
    gettext_noop('Frankfurt'),
    gettext_noop('Hamburg'),
    gettext_noop('Houston'),
    gettext_noop('Istanbul'),
    gettext_noop('Istaravshan'),
    gettext_noop('Izmir'),
    gettext_noop('Karaganda'),
    gettext_noop('Kazan'),
    gettext_noop('Khorog'),
    gettext_noop('Khujand'),
    gettext_noop('Kulob'),
    gettext_noop('London'),
    gettext_noop('Los Angeles'),
    gettext_noop('Manchester'),
    gettext_noop('Miami'),
    gettext_noop('Moscow'),
    gettext_noop('Munich'),
    gettext_noop('Namangan'),
    gettext_noop('New York'),
    gettext_noop('Novosibirsk'),
    gettext_noop('Osh'),
    gettext_noop('Saint Petersburg'),
    gettext_noop('Samarkand'),
    gettext_noop('Sharjah'),
    gettext_noop('Shymkent'),
    gettext_noop('Tashkent'),
    gettext_noop('Yekaterinburg'),
]

SPECIALTIES = [
    gettext_noop('General practitioner'),
    gettext_noop('Cardiologist'),
    gettext_noop('Neurologist'),
    gettext_noop('Pediatrician'),
    gettext_noop('Gynecologist'),
    gettext_noop('Dermatologist'),
    gettext_noop('Endocrinologist'),
    gettext_noop('Gastroenterologist'),
    gettext_noop('Ophthalmologist'),
    gettext_noop('Dentist'),
    gettext_noop('Urologist'),
    gettext_noop('ENT specialist'),
    gettext_noop('Orthopedist'),
    gettext_noop('Surgeon'),
    gettext_noop('Pulmonologist'),
]

DJANGO_PASSWORD_HELP = [
    gettext_noop('Your password can’t be too similar to your other personal information.'),
    gettext_noop('Your password can’t be a commonly used password.'),
    gettext_noop('Your password can’t be entirely numeric.'),
    gettext_noop('The password is too similar to the %(verbose_name)s.'),
    gettext_noop('This password is too common.'),
    gettext_noop('This password is entirely numeric.'),
    ngettext_lazy('Your password must contain at least %(min_length)d character.',
                  'Your password must contain at least %(min_length)d characters.'),
    ngettext_lazy('This password is too short. It must contain at least %d character.',
                  'This password is too short. It must contain at least %d characters.'),
]
