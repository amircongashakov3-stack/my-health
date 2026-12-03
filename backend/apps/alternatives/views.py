from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.pharmacies import services as pharmacy_services
from apps.pharmacies.models import DataSource

from . import compare, safety, services
from .models import MedicineProduct, ProductLink, SavedComparison, SourceSyncRun
from django.utils.translation import gettext


def _product_or_404(pk):
    product = services.get_product(pk)
    if product is None:
        raise Http404
    return product


@login_required
def dashboard(request):
    mine = services.my_medicines(request.user)
    links = list(services.links_for(request.user))
    by_med, by_item = {}, {}
    for link in links:
        (by_med if link.medication_id else by_item).setdefault(
            link.medication_id or link.prescription_item_id, []).append(link)
    return render(request, 'alternatives/dashboard.html', {
        'form': services.SearchForm(),
        'medications': [(m, by_med.get(m.pk, [])) for m in mine['medications']],
        'items': [(i, by_item.get(i.pk, [])) for i in mine['items']],
        'attention': [link for link in links if link.needs_reconfirmation],
        'saved': SavedComparison.objects.filter(user=request.user)[:5],
        'product_count': MedicineProduct.objects.filter(status=MedicineProduct.Status.ACTIVE).count(),
        'demo_only': not MedicineProduct.objects.exclude(source__kind=DataSource.Kind.DEMO).exists(),
        'notices': safety.notices('substitution', 'not_equivalence', 'demo'),
    })


@login_required
def search(request):
    form, products = services.search(request.GET)
    page = Paginator(products, 25).get_page(request.GET.get('page'))
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'alternatives/search.html', {
        'form': form, 'page': page, 'searched': bool(request.GET), 'query': query.urlencode(),
        'notices': safety.notices('substitution', 'demo'),
    })


@login_required
def product_detail(request, pk):
    product = _product_or_404(pk)
    return render(request, 'alternatives/product.html', {
        'product': product, 'facts': services.facts(product),
        'rx': compare.prescription_status(product, services.user_country(request.user)),
        'evidence': product.evidence.all(),
        'catalog_items': product.catalog_items.filter(is_active=True),
        'my_links': services.links_for(request.user).filter(product=product),
        'notices': safety.notices('substitution', 'jurisdiction') + (safety.notices('demo') if product.is_demo else []),
    })


@login_required
def product_matches(request, pk):
    product = _product_or_404(pk)
    return render(request, 'alternatives/matches.html', {
        'product': product, 'result': compare.matches(product) if product.is_active else {'groups': [], 'count': 0},
        'notices': safety.notices(*safety.COMPARISON) + (safety.notices('demo') if product.is_demo else []),
    })


@login_required
def product_offers(request, pk):
    product = _product_or_404(pk)
    try:
        offers = services.offers(request.user, product)
    except pharmacy_services.CityRequired:
        offers = None
    return render(request, 'alternatives/offers.html', {
        'product': product, 'offers': offers, 'no_city': offers is None,
        'currency_groups': pharmacy_services.group_by_currency(offers or []),
        'notices': safety.notices('no_ranking') + (safety.notices('demo') if product.is_demo else []),
    })


def _render_compare(request, ids, saved=None):
    context = {'ids': ids, 'saved': saved, 'notices': safety.notices(*safety.COMPARISON)}
    try:
        context['table'] = services.side_by_side(ids)
    except services.CompareError as exc:
        context['error'] = str(exc)
    if context.get('table') and any(p.is_demo for p in context['table']['products']):
        context['notices'] += safety.notices('demo')
    if saved is not None:
        context['changed'] = saved.changed_products()
    return render(request, 'alternatives/compare.html', context, status=400 if context.get('error') else 200)


@login_required
def compare_view(request):
    raw = request.GET.getlist('ids')
    try:
        ids = services.parse_ids(','.join(raw))
    except services.CompareError as exc:
        return render(request, 'alternatives/compare.html', {'error': str(exc), 'notices': safety.notices(
            *safety.COMPARISON)}, status=400 if raw else 200)
    return _render_compare(request, ids)


@login_required
@require_POST
def compare_save(request):
    try:
        saved = services.save_comparison(request.user, services.parse_ids(request.POST.get('ids')),
                                         request.POST.get('title', ''), request=request)
    except services.CompareError as exc:
        messages.error(request, str(exc))
        return redirect('alternatives:saved')
    messages.success(request, gettext('Comparison saved.'))
    return redirect('alternatives:saved_detail', pk=saved.pk)


@login_required
def saved_list(request):
    saved = list(SavedComparison.objects.filter(user=request.user).prefetch_related('products__source'))
    return render(request, 'alternatives/saved.html', {'saved': saved})


@login_required
def saved_detail(request, pk):
    saved = get_object_or_404(SavedComparison, pk=pk, user=request.user)
    return _render_compare(request, saved.product_order, saved=saved)


@login_required
@require_POST
def saved_delete(request, pk):
    saved = get_object_or_404(SavedComparison, pk=pk, user=request.user)
    services.delete_comparison(request.user, saved, request=request)
    messages.success(request, gettext('Comparison deleted.'))
    return redirect('alternatives:saved')


@login_required
def sources(request):
    rows = []
    for source in DataSource.objects.filter(provides_product_data=True).select_related('jurisdiction') \
            .annotate(active_products=Count('products', filter=Q(products__status='active'))):
        rows.append({'source': source, 'last_run': SourceSyncRun.objects.filter(source=source).first()})
    return render(request, 'alternatives/sources.html', {
        'rows': rows, 'notices': safety.notices('jurisdiction', 'demo')})


# ---------------------------------------------------------------- personal links

def _target(request):
    """The user's own medication or confirmed prescription item (else 404)."""
    med_id = request.GET.get('medication') or request.POST.get('medication')
    item_id = request.GET.get('item') or request.POST.get('item')
    if med_id and str(med_id).isdigit() and not item_id:
        medication = services.own_medication(request.user, int(med_id))
        if medication is not None:
            return medication, None
    if item_id and str(item_id).isdigit() and not med_id:
        item = services.own_confirmed_item(request.user, int(item_id))
        if item is not None:
            return None, item
    raise Http404


@login_required
@require_http_methods(['GET', 'POST'])
def link(request):
    medication, item = _target(request)
    name, strength, _ = services.target_text(medication, item)
    if request.method == 'POST':
        product = get_object_or_404(MedicineProduct, pk=request.POST.get('product') or 0)
        try:
            services.create_link(request.user, product, medication=medication, item=item,
                                 confirm=request.POST.get('confirm') == 'yes', request=request)
        except services.LinkError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, gettext('“{brand_name}” is linked for your information. Nothing else was changed.').format(brand_name=product.brand_name))
            return redirect(reverse('alternatives:product', args=[product.pk]))
    query = request.GET.get('q', name)
    form, products = services.search({'q': query})
    existing = ProductLink.objects.filter(user=request.user, medication=medication, prescription_item=item) \
        .select_related('product')
    return render(request, 'alternatives/link.html', {
        'medication': medication, 'item': item, 'target_name': f'{name} {strength}'.strip(), 'query': query,
        'products': products[:30], 'existing': existing, 'notices': safety.notices('informational_link', 'substitution'),
    })


@login_required
@require_POST
def link_reconfirm(request, pk):
    item = get_object_or_404(ProductLink, pk=pk, user=request.user)
    try:
        services.reconfirm_link(request.user, item, request=request)
    except services.LinkError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, gettext('Link confirmed again with the current product information.'))
    return redirect('alternatives:dashboard')


@login_required
@require_POST
def link_delete(request, pk):
    item = get_object_or_404(ProductLink, pk=pk, user=request.user)
    services.delete_link(request.user, item, request=request)
    messages.success(request, gettext('Link removed. Your medicine records are unchanged.'))
    return redirect('alternatives:dashboard')
