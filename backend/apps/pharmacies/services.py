"""Pharmacy Finder logic shared by web views and the REST API.

City rule: everything a user sees is limited to the city in their profile.
There is no parameter to search another city. Location from the browser is
only used in the browser (distance sorting) and never sent to the server.
"""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.db.models import Case, Count, F, IntegerField, Min, Q, Value, When
from django.utils import timezone

from .currency import currency_for_country
from .models import CatalogMedicine, FavoritePharmacy, Offer, Pharmacy, PharmacyView, SearchQuery
from django.utils.translation import gettext, gettext_lazy

# Offers without a price always go last.
SORTS = {
    'price': (F('price').asc(nulls_last=True), 'medicine__name', 'id'),
    '-price': (F('price').desc(nulls_last=True), 'medicine__name', 'id'),
    'name': ('medicine__name', 'medicine__strength_value', F('price').asc(nulls_last=True), 'id'),
    'updated': ('-data_updated_at', 'id'),
}
DEFAULT_SORT = 'price'
COMPARISON_NOTE = (gettext_lazy('Products with the same active ingredient are not automatically interchangeable. '
                   'Strength, form, release type and inactive ingredients can differ. Ask your doctor '
                   'or pharmacist before switching.'))


class CityRequired(Exception):
    """The user has not chosen a city in their profile."""


def user_city(user):
    if not user.city_id:
        raise CityRequired(gettext('Choose your city in your profile to use Pharmacy Finder.'))
    return user.city


def local_currency(user):
    return currency_for_country(user.country or (user.city.country if user.city_id else None))


def pharmacies_in_city(user):
    city = user_city(user)
    # City *and* its country, so a mismatched record can never leak in.
    return (Pharmacy.objects.filter(city=city, country_id=city.country_id, is_active=True)
            .select_related('source', 'city'))


def get_pharmacy(user, pk):
    """A pharmacy of the user's city, or Pharmacy.DoesNotExist."""
    return pharmacies_in_city(user).get(pk=pk)


def offers_in_city(user):
    city = user_city(user)
    return (Offer.objects.filter(pharmacy__city=city, pharmacy__country_id=city.country_id,
                                 pharmacy__is_active=True, medicine__is_active=True)
            .select_related('pharmacy', 'pharmacy__source', 'medicine', 'source'))


def parse_price(value):
    if value in (None, ''):
        return None
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(gettext('Enter a valid price.'))
    if price < 0:
        raise ValueError(gettext('The price cannot be negative.'))
    return price


def currency_first(user):
    """Order key: the user's local currency first, then other currencies apart.
    Prices in different currencies are never compared with each other."""
    local = local_currency(user)
    return (Case(When(currency=local, then=Value(0)), default=Value(1), output_field=IntegerField()),
            'currency')


def search_offers(user, *, q='', max_price=None, in_stock=False, sort=DEFAULT_SORT, record=True):
    """Offers in the user's city matching a medicine name or active ingredient.

    ``max_price`` is in the user's local currency; offers in another currency
    cannot be checked against it (no conversion) and are left out."""
    q = (q or '').strip()[:120]
    qs = offers_in_city(user)
    if q:
        qs = qs.filter(Q(medicine__name__icontains=q) | Q(medicine__active_ingredient__icontains=q))
    if max_price is not None:
        qs = qs.filter(price__isnull=False, price__lte=max_price, currency=local_currency(user))
    if in_stock:
        qs = qs.filter(availability__in=[Offer.Availability.IN_STOCK, Offer.Availability.LIMITED])
    sort = sort if sort in SORTS else DEFAULT_SORT
    qs = qs.order_by(*currency_first(user), *SORTS[sort])
    results = list(qs)
    if record and q:
        SearchQuery.objects.create(
            user=user, text=q, city=user.city,
            filters={k: v for k, v in {'max_price': str(max_price) if max_price is not None else None,
                                       'in_stock': in_stock or None, 'sort': sort}.items() if v},
            results=len(results))
    return results


def catalog_search(q=''):
    qs = CatalogMedicine.objects.filter(is_active=True).select_related('source')
    q = (q or '').strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(active_ingredient__icontains=q))
    return qs


def medicine_prices(user, medicine):
    """Offers for one catalogue medicine in the user's city, cheapest first."""
    return list(offers_in_city(user).filter(medicine=medicine)
                .order_by(*currency_first(user), *SORTS['price']).prefetch_related('history'))


def group_by_currency(offers):
    """[(currency, [offers…]), …] in the given order — one block per currency."""
    groups = []
    for offer in offers:
        key = offer.currency or ''
        if not groups or groups[-1][0] != key:
            groups.append((key, []))
        groups[-1][1].append(offer)
    return groups


def comparison(user, *, ingredient='', medicine=None):
    """Group catalogue products with the same active ingredient by strength and form.

    Only facts are returned (ingredient, strength, form, manufacturer, prices in
    the user's city). Nothing is labelled as equivalent or interchangeable."""
    if medicine is not None:
        ingredient = medicine.active_ingredient
    ingredient = (ingredient or '').strip()
    if not ingredient:
        return {'ingredient': '', 'groups': [], 'note': COMPARISON_NOTE}
    products = list(CatalogMedicine.objects.filter(is_active=True, active_ingredient__iexact=ingredient)
                    .select_related('source')
                    .order_by('strength_value', 'form', 'name'))
    stats = {}
    if products and user.city_id:
        rows = (Offer.objects.filter(medicine__in=products, pharmacy__city=user.city,
                                     pharmacy__country_id=user.city.country_id,
                                     pharmacy__is_active=True, price__isnull=False)
                .values('medicine_id', 'currency')
                .annotate(min_price=Min('price'), pharmacies=Count('pharmacy', distinct=True),
                          available=Count('pharmacy', distinct=True,
                                          filter=Q(availability__in=['in_stock', 'limited']))))
        for row in rows:
            stats.setdefault(row['medicine_id'], []).append(row)
    groups = defaultdict(list)
    for product in products:
        groups[(product.strength, product.form)].append(
            {'product': product, 'prices': stats.get(product.pk, []),
             'is_reference': medicine is not None and product.pk == medicine.pk})
    return {
        'ingredient': products[0].active_ingredient if products else ingredient,
        'groups': [{'strength': strength, 'form': form,
                    'form_label': CatalogMedicine.Form(form).label if form in CatalogMedicine.Form.values else form,
                    'items': items}
                   for (strength, form), items in groups.items()],
        'note': COMPARISON_NOTE,
    }


# ---------------------------------------------------------------- per-user

def record_view(user, pharmacy):
    PharmacyView.objects.update_or_create(user=user, pharmacy=pharmacy,
                                          defaults={'last_viewed_at': timezone.now()})


def set_favorite(user, pharmacy, on=True):
    if on:
        FavoritePharmacy.objects.get_or_create(user=user, pharmacy=pharmacy)
    else:
        FavoritePharmacy.objects.filter(user=user, pharmacy=pharmacy).delete()


def is_favorite(user, pharmacy):
    return FavoritePharmacy.objects.filter(user=user, pharmacy=pharmacy).exists()


def dashboard(user):
    data = {
        'recent_searches': list(SearchQuery.objects.filter(user=user)[:6]),
        'favorites': list(FavoritePharmacy.objects.filter(user=user).select_related('pharmacy__city', 'pharmacy__source')),
        'recent_views': list(PharmacyView.objects.filter(user=user, pharmacy__is_active=True)
                             .select_related('pharmacy__source', 'pharmacy__city')[:6]),
        'latest_updates': [],
    }
    if user.city_id:
        data['latest_updates'] = list(offers_in_city(user).filter(price__isnull=False)
                                      .order_by('-data_updated_at')[:8])
    return data


def map_points(pharmacies):
    """Plain data for the map; pharmacies without coordinates are excluded."""
    return [{'id': p.pk, 'name': p.name, 'lat': float(p.latitude), 'lng': float(p.longitude),
             'address': p.address, 'demo': p.is_demo}
            for p in pharmacies if p.has_location]
