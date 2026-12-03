"""Medicine Alternatives API (/api/v1/…). Sign-in required (session + CSRF).

Reference data (products, ingredients, sources) is the same for every
signed-in user; personal data (product links, saved comparisons) is limited
to its owner (others → 404). Prices: the user's profile city only.
Comparison responses always carry the medical safety notices."""

from django.db.models import Count, Q
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.pharmacies import services as pharmacy_services
from apps.pharmacies.models import DataSource

from . import compare, safety, services
from .models import ActiveIngredient, MedicineProduct, SavedComparison, SourceSyncRun, search_key
from django.utils.translation import gettext


def source_data(source):
    return {'code': source.code, 'name': source.name, 'kind': source.kind, 'is_demo': source.is_demo,
            'jurisdiction': source.jurisdiction.code if source.jurisdiction_id else None,
            'license': source.license, 'attribution': source.attribution}


def product_summary(p):
    return {
        'id': p.pk, 'brand_name': p.brand_name, 'is_demo': p.is_demo, 'status': p.status,
        'ingredients': [{'substance': line.ingredient.name, 'active_moiety': line.ingredient.active_moiety.name,
                         'strength_text': line.strength_text,
                         'numerator': {'value': str(line.numerator_value) if line.numerator_value is not None else None,
                                       'unit': line.numerator_unit},
                         'denominator': ({'value': str(line.denominator_value), 'unit': line.denominator_unit}
                                         if line.denominator_unit else None),
                         'basis': line.basis} for line in p.ingredients.all()],
        'dose_form': {'code': p.dose_form.code, 'name': p.dose_form.name} if p.dose_form_id else None,
        'routes': [{'code': r.code, 'name': r.name} for r in p.routes.all()],
        'release': p.release,
        'registration_country': p.registration_country.code if p.registration_country_id else None,
        'package': {'text': p.package_text, 'quantity': str(p.package_quantity) if p.package_quantity else None,
                    'unit': p.package_unit},
        'source': source_data(p.source), 'data_updated_at': p.data_updated_at,
    }


def product_detail(p, user):
    rx = compare.prescription_status(p, services.user_country(user))
    return {**product_summary(p),
            'manufacturer': ({'name': p.manufacturer.name,
                              'country': p.manufacturer.country.code if p.manufacturer.country_id else None,
                              'country_text': p.manufacturer.country_text} if p.manufacturer_id else None),
            'marketing_holder': p.marketing_holder or None,
            'country_of_manufacture': p.country_of_manufacture.code if p.country_of_manufacture_id else None,
            'registration_number': p.registration_number or None,
            'prescription_status': {'state': rx['state'], 'value': rx['value'], 'country': rx['country'],
                                    'note': rx['note']},
            'characteristics': [{'attribute': f['attribute'], 'value': f['value'], 'verification': f['state']}
                                for f in services.facts(p)],
            'evidence': [{'attribute': e.attribute, 'value_as_published': e.value_as_published,
                          'status': e.status, 'source': e.source.code, 'retrieved_at': e.retrieved_at}
                         for e in p.evidence.all()],
            'pharmacy_catalog_items': list(p.catalog_items.values_list('pk', flat=True)),
            'notices': safety.notices('substitution', 'jurisdiction') + (safety.notices('demo') if p.is_demo else [])}


def dimension_data(d):
    return {'key': d.key, 'label': d.label, 'status': d.status, 'reference': d.reference or None,
            'other': d.other or None, 'note': d.note or None}


class ProductViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return compare.with_details(MedicineProduct.objects.all())

    def list(self, request):
        form, products = services.search(request.query_params)
        if form.errors:
            raise ValidationError(form.errors)
        page = self.paginate_queryset(products)
        return self.get_paginated_response([product_summary(p) for p in page])

    def retrieve(self, request, pk=None):
        return Response(product_detail(self.get_object(), request.user))

    @action(detail=True, methods=['get'])
    def matches(self, request, pk=None):
        product = self.get_object()
        if not product.is_active:
            raise ValidationError({'detail': gettext('This product is not active; matching is not shown.')})
        result = compare.matches(product)
        return Response({
            'reference': product_summary(product),
            'groups': [{'key': g['key'], 'label': g['label'], 'description': g['description'],
                        'products': [{**product_summary(c.product),
                                      'differences': [dimension_data(d) for d in c.differences]}
                                     for c in g['items']]} for g in result['groups']],
            'ordering': gettext('by name — never by suitability or price'),
            'notices': safety.notices(*safety.COMPARISON) + (safety.notices('demo') if product.is_demo else [])})

    @action(detail=False, methods=['get'])
    def compare(self, request):
        try:
            table = services.side_by_side(services.parse_ids(request.query_params.get('ids')))
        except services.CompareError as exc:
            raise ValidationError({'ids': str(exc)})
        return Response(_table_data(table))

    @action(detail=True, methods=['get'])
    def offers(self, request, pk=None):
        product = self.get_object()
        try:
            offers = services.offers(request.user, product)
        except pharmacy_services.CityRequired as exc:
            raise ValidationError({'city': str(exc)})
        return Response({'product': product.pk, 'is_demo': product.is_demo, 'city': request.user.city.name,
                         'currency_note': gettext('Prices in different currencies are listed separately and never converted.'),
                         'offers': [{'pharmacy': {'id': o.pharmacy_id, 'name': o.pharmacy.name},
                                     'catalog_item': o.medicine_id, 'price': str(o.price) if o.price is not None else None,
                                     'currency': o.currency or None, 'availability': o.availability,
                                     'is_demo': o.is_demo, 'is_stale': o.is_stale, 'source': o.source.code,
                                     'data_updated_at': o.data_updated_at} for o in offers],
                         'notices': safety.notices('no_ranking') + (safety.notices('demo') if product.is_demo else [])})


def _table_data(table):
    products = table['products']
    return {'products': [product_summary(p) for p in products], 'reference': products[0].pk,
            'rows': [{'key': row['key'], 'label': row['label'],
                      'cells': [{'product': p.pk, 'value': c['value'], 'status': c['status'], 'note': c.get('note') or None}
                                for p, c in zip(products, row['cells'])]} for row in table['rows']],
            'summary': [{'product': p.pk, 'group': g['key'] if g else None} for p, g in zip(products, table['groups'])],
            'notices': safety.notices(*safety.COMPARISON) + (safety.notices('demo') if products[0].is_demo else [])}


class IngredientViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = ActiveIngredient.objects.select_related('moiety', 'source').prefetch_related('names')
        q = self.request.query_params.get('q', '')
        if len(q) > 120:
            raise ValidationError({'q': gettext('At most 120 characters.')})
        if q.strip():
            qs = qs.filter(search_key__contains=search_key(q))
        return qs

    def _data(self, i):
        return {'id': i.pk, 'name': i.name, 'active_moiety': {'id': i.active_moiety.pk, 'name': i.active_moiety.name},
                'is_salt': i.is_salt, 'names': [{'name': n.name, 'language': n.language, 'kind': n.kind}
                                                for n in i.names.all()],
                'is_demo': i.source.is_demo, 'source': i.source.code}

    def list(self, request):
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([self._data(i) for i in page])

    def retrieve(self, request, pk=None):
        return Response(self._data(self.get_object()))

    @action(detail=True, methods=['get'])
    def products(self, request, pk=None):
        ingredient = self.get_object()
        moiety = ingredient.active_moiety
        qs = compare.with_details(MedicineProduct.objects.filter(
            status=MedicineProduct.Status.ACTIVE).filter(
            Q(ingredients__ingredient=moiety) | Q(ingredients__ingredient__moiety=moiety)).distinct())
        page = self.paginate_queryset(list(qs))
        return self.get_paginated_response([product_summary(p) for p in page])


class SourceViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return DataSource.objects.filter(provides_product_data=True).select_related('jurisdiction').annotate(
            active_products=Count('products', filter=Q(products__status='active')))

    def list(self, request):
        page = self.paginate_queryset(list(self.get_queryset()))
        out = []
        for s in page:
            run = SourceSyncRun.objects.filter(source=s).first()
            out.append({**source_data(s), 'provides_rx_status': s.provides_rx_status,
                        'active_products': s.active_products, 'last_synced_at': s.last_synced_at,
                        'last_import': ({'result': run.result, 'mode': run.mode, 'dry_run': run.dry_run,
                                         'finished_at': run.finished_at} if run else None)})
        return self.get_paginated_response(out)


class ProductLinkViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """Own links only. POST {"product", "medication" | "prescription_item", "confirm": true}."""

    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return services.links_for(self.request.user)

    def _data(self, link):
        return {'id': link.pk, 'product': product_summary(link.product),
                'medication': link.medication_id, 'prescription_item': link.prescription_item_id,
                'confirmed_at': link.confirmed_at, 'needs_reconfirmation': link.needs_reconfirmation,
                'product_active': link.product.is_active,
                'notices': safety.notices('informational_link')}

    def list(self, request):
        page = self.paginate_queryset(list(self.get_queryset()))
        return self.get_paginated_response([self._data(link) for link in page])

    def create(self, request):
        data = request.data
        product = MedicineProduct.objects.filter(pk=data.get('product') if isinstance(data.get('product'), int) else 0).first()
        if product is None:
            raise ValidationError({'product': gettext('Give the id of an existing product.')})
        medication = item = None
        if isinstance(data.get('medication'), int):
            medication = services.own_medication(request.user, data['medication'])
            if medication is None:
                raise NotFound(gettext('No such medication.'))
        if isinstance(data.get('prescription_item'), int):
            item = services.own_confirmed_item(request.user, data['prescription_item'])
            if item is None:
                raise NotFound(gettext('No such item in your confirmed prescriptions.'))
        try:
            link = services.create_link(request.user, product, medication=medication, item=item,
                                        confirm=data.get('confirm') is True, request=request)
        except services.LinkError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response(self._data(link), status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        services.delete_link(self.request.user, instance, request=self.request)

    @action(detail=True, methods=['post'])
    def reconfirm(self, request, pk=None):
        link = self.get_object()
        try:
            services.reconfirm_link(request.user, link, request=request)
        except services.LinkError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response(self._data(link))


class SavedComparisonViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin,
                             viewsets.GenericViewSet):
    """Own saved comparisons only. POST {"ids": [1, 2], "title": "…"}."""

    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return SavedComparison.objects.filter(user=self.request.user)

    def _data(self, saved, table=None):
        out = {'id': saved.pk, 'title': saved.title, 'products': saved.product_order, 'created_at': saved.created_at,
               'changed_products': [p.pk for p in saved.changed_products()]}
        if table is not None:
            out['table'] = _table_data(table)
        return out

    def list(self, request):
        page = self.paginate_queryset(list(self.get_queryset()))
        return self.get_paginated_response([self._data(s) for s in page])

    def retrieve(self, request, pk=None):
        saved = self.get_object()
        return Response(self._data(saved, services.side_by_side(saved.product_order)))

    def create(self, request):
        ids = request.data.get('ids')
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            raise ValidationError({'ids': gettext('Give a list of 2–4 product ids.')})
        title = request.data.get('title', '')
        if not isinstance(title, str) or len(title) > 120:
            raise ValidationError({'title': gettext('At most 120 characters.')})
        try:
            saved = services.save_comparison(request.user, services.parse_ids(','.join(map(str, ids))), title,
                                             request=request)
        except services.CompareError as exc:
            raise ValidationError({'ids': str(exc)})
        return Response(self._data(saved), status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        services.delete_comparison(self.request.user, instance, request=self.request)
