from django import template

register = template.Library()


@register.filter
def signed(value, places=1):
    """Format a change with an explicit sign: +1.5, −2, 0. Neutral wording only."""
    if value is None or value == '':
        return '—'
    places = int(places)
    number = float(value)
    text = f'{abs(number):.{places}f}'
    if number > 0:
        return f'+{text}'
    if number < 0:
        return f'−{text}'
    return text
