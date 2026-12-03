from django import template

from backend_2.son.rekomendacii import rasschitat_vozrast
from backend_2.son.servisy import podpis_dlitelnosti

register = template.Library()


@register.filter(name='duration')
def dlitelnost(minuty):
    return podpis_dlitelnosti(minuty)


@register.filter(name='hours')
def chasy(minuty):
    return '—' if minuty is None else f'{minuty / 60:.1f}'


@register.simple_tag(name='age_label')
def podpis_vozrasta(profil):
    vozrast = rasschitat_vozrast(profil)
    return vozrast.label() if vozrast else ''
