from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import services
from .models import CatalogMedicine, CityLocation, DataSource, Pharmacy
from django.utils.translation import gettext


def _map_config(user, pharmacies):
    centre = CityLocation.objects.filter(city_id=user.city_id).first()
    return {
        'center': [float(centre.latitude), float(centre.longitude)] if centre else None,
        'points': services.map_points(pharmacies),
        'tile_url': settings.MAP_TILE_URL,
        'attribution': settings.MAP_ATTRIBUTION,
    }


def _no_city(request):
    return render(request, 'pharmacies/no_city.html', status=200)


def _sources():
    return DataSource.objects.all()


@login_required
def index(request):
    data = services.dashboard(request.user)
    if not request.user.city_id:
        return render(request, 'pharmacies/no_city.html', {**data})
    pharmacies = list(services.pharmacies_in_city(request.user))
    favorite_ids = {f.pharmacy_id for f in data['favorites']}
    return render(request, 'pharmacies/index.html', {
        **data, 'pharmacies': pharmacies, 'favorite_ids': favorite_ids,
        'map_config': _map_config(request.user, pharmacies),
        'currency': services.local_currency(request.user),
        'has_demo': any(p.is_demo for p in pharmacies), 'sources': _sources(),
        'catalog_size': CatalogMedicine.objects.filter(is_active=True).count(),
    })


@login_required
def search(request):
    if not request.user.city_id:
        return _no_city(request)
    q = request.GET.get('q', '').strip()
    in_stock = request.GET.get('in_stock') == '1'
    sort = request.GET.get('sort', services.DEFAULT_SORT)
    error = None
    try:
        max_price = services.parse_price(request.GET.get('max_price'))
    except ValueError as exc:
        max_price, error = None, str(exc)
    results = services.search_offers(request.user, q=q, max_price=max_price, in_stock=in_stock,
                                     sort=sort) if q and error is None else []
    pharmacies = {o.pharmacy_id: o.pharmacy for o in results}.values()
    return render(request, 'pharmacies/search.html', {
        'q': q, 'in_stock': in_stock, 'sort': sort if sort in services.SORTS else services.DEFAULT_SORT,
        'currency_groups': services.group_by_currency(results),
        'max_price': request.GET.get('max_price', ''), 'error': error, 'results': results,
        'map_config': _map_config(request.user, pharmacies),
        'currency': services.local_currency(request.user),
        'catalog_matches': list(services.catalog_search(q)[:12]) if q else [],
        'has_demo': any(o.is_demo for o in results),
    })


@login_required
def pharmacy_detail(request, pk):
    if not request.user.city_id:
        return _no_city(request)
    try:
        pharmacy = services.get_pharmacy(request.user, pk)
    except Pharmacy.DoesNotExist:
        raise Http404(gettext('Not a pharmacy in your city'))
    services.record_view(request.user, pharmacy)
    offers = list(pharmacy.offers.select_related('medicine', 'source').prefetch_related('history')
                  .order_by('medicine__name', 'medicine__strength_value'))
    return render(request, 'pharmacies/pharmacy.html', {
        'pharmacy': pharmacy, 'offers': offers,
        'is_favorite': services.is_favorite(request.user, pharmacy),
        'map_config': _map_config(request.user, [pharmacy]),
    })


@login_required
@require_POST
def favorite(request, pk):
    try:
        pharmacy = services.get_pharmacy(request.user, pk)
    except (Pharmacy.DoesNotExist, services.CityRequired):
        raise Http404
    on = request.POST.get('on') == '1'
    services.set_favorite(request.user, pharmacy, on)
    messages.success(request, (gettext('{name} was added to favourites.') if on
                               else gettext('{name} was removed from favourites.')).format(name=pharmacy.name))
    target = request.POST.get('next', '')
    if not (target.startswith('/app/') and '//' not in target):
        target = f'/app/pharmacies/{pharmacy.pk}/'
    return redirect(target)


@login_required
def medicine_detail(request, pk):
    medicine = get_object_or_404(CatalogMedicine.objects.select_related('source'), pk=pk, is_active=True)
    offers = services.medicine_prices(request.user, medicine) if request.user.city_id else []
    return render(request, 'pharmacies/medicine.html', {
        'medicine': medicine, 'offers': offers, 'no_city': not request.user.city_id,
        'currency_groups': services.group_by_currency(offers),
        'currency': services.local_currency(request.user) if request.user.city_id else '',
    })


@login_required
def compare(request):
    medicine = None
    medicine_id = request.GET.get('medicine', '')
    if medicine_id:
        if not medicine_id.isdigit():
            raise Http404
        medicine = get_object_or_404(CatalogMedicine, pk=int(medicine_id), is_active=True)
    ingredient = request.GET.get('ingredient', '').strip()
    result = services.comparison(request.user, ingredient=ingredient, medicine=medicine)
    ingredients = (CatalogMedicine.objects.filter(is_active=True)
                   .values_list('active_ingredient', flat=True).distinct().order_by('active_ingredient'))
    return render(request, 'pharmacies/compare.html', {
        **result, 'medicine': medicine, 'ingredients': ingredients, 'no_city': not request.user.city_id,
    })
