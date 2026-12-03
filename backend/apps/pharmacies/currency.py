"""Local currencies of the supported countries and price formatting.

Prices are shown in the currency the source reported. MY HEALTH does not
convert currencies (no reliable exchange-rate source is connected).
"""

from decimal import ROUND_HALF_UP, Decimal

COUNTRY_CURRENCY = {
    'TJ': 'TJS', 'UZ': 'UZS', 'KZ': 'KZT', 'KG': 'KGS', 'RU': 'RUB', 'TR': 'TRY',
    'AE': 'AED', 'DE': 'EUR', 'GB': 'GBP', 'US': 'USD',
}
SYMBOLS = {'EUR': '€', 'GBP': '£', 'USD': '$', 'RUB': '₽', 'TRY': '₺', 'KZT': '₸'}
# Currencies normally shown without decimals.
NO_DECIMALS = {'UZS', 'KZT'}


def currency_for_country(country):
    code = getattr(country, 'code', country)
    return COUNTRY_CURRENCY.get(code or '', '')


def format_price(amount, currency):
    if amount is None:
        return ''
    places = Decimal('1') if currency in NO_DECIMALS else Decimal('0.01')
    value = Decimal(amount).quantize(places, rounding=ROUND_HALF_UP)
    text = f'{value:,}'.replace(',', ' ')  # narrow no-break space as thousands separator
    symbol = SYMBOLS.get(currency)
    return f'{symbol}{text}' if symbol and currency in {'USD', 'GBP'} else f'{text} {symbol or currency}'
