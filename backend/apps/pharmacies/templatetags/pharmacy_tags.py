from django import template

from ..currency import format_price

register = template.Library()


@register.filter
def money(amount, currency):
    """{{ offer.price|money:offer.currency }} → '21.49 TJS', '$4.20'."""
    return format_price(amount, currency) if amount is not None else '—'
