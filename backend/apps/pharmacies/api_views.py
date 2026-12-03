"""Pharmacy Finder API.

* Pharmacies, offers and prices: only the user's profile city. No city → 400
  with a clear message (never a silent fallback to other cities).
* Catalogue: shared reference data, read-only.
* Favourites / history: strictly per user.
"""

from django.shortcuts import get_object_or_404
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .models import CatalogMedicine, FavoritePharmacy, Pharmacy
from .serializers import (CatalogMedicineSerializer, FavoriteSerializer, OfferSerializer,
                          OfferWithHistorySerializer, PharmacySerializer)
from django.utils.translation import gettext


def _city_or_400(user):
    try:
        return services.user_city(user)
    except services.CityRequired as exc:
        raise ValidationError({'city': str(exc)})


class PharmacyViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """/api/v1/pharmacies/ (user's city only), /{id}/, /search/, /{id}/inventory/"""

    serializer_class = PharmacySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        _city_or_400(self.request.user)
        qs = services.pharmacies_in_city(self.request.user)
        demo = self.request.query_params.get('demo')
        if demo in ('0', 'false'):
            qs = qs.exclude(source__kind='demo')
        elif demo in ('1', 'true'):
            qs = qs.filter(source__kind='demo')
        return qs

    def retrieve(self, request, *args, **kwargs):
        pharmacy = self.get_object()
        services.record_view(request.user, pharmacy)
        data = self.get_serializer(pharmacy).data
        data['is_favorite'] = services.is_favorite(request.user, pharmacy)
        return Response(data)

    @action(detail=False, methods=['get'])
    def search(self, request):
        city = _city_or_400(request.user)
        q = request.query_params.get('q', '').strip()
        if not q:
            raise ValidationError({'q': gettext('Enter a medicine name or active ingredient.')})
        try:
            max_price = services.parse_price(request.query_params.get('max_price'))
        except ValueError as exc:
            raise ValidationError({'max_price': str(exc)})
        sort = request.query_params.get('sort', services.DEFAULT_SORT)
        if sort not in services.SORTS:
            raise ValidationError({'sort': gettext('Use one of {sorted}.').format(sorted=sorted(services.SORTS))})
        in_stock = request.query_params.get('in_stock') in ('1', 'true')
        offers = services.search_offers(request.user, q=q, max_price=max_price, in_stock=in_stock, sort=sort)
        return Response({'city': city.name, 'query': q, 'count': len(offers),
                         'local_currency': services.local_currency(request.user),
                         'currency_note': gettext('Prices are in the currency each source reported. '
                                          'They are not converted and must not be compared across currencies.'),
                         'currencies': sorted({o.currency for o in offers if o.currency}),
                         'results': OfferSerializer(offers, many=True).data})

    @action(detail=True, methods=['get'])
    def inventory(self, request, pk=None):
        pharmacy = self.get_object()
        offers = pharmacy.offers.select_related('medicine', 'source', 'pharmacy').prefetch_related('history')
        return Response({'pharmacy': pharmacy.pk, 'is_demo': pharmacy.is_demo,
                         'provides_prices': pharmacy.source.provides_prices,
                         'results': OfferWithHistorySerializer(offers, many=True).data})


class CatalogViewSet(viewsets.ReadOnlyModelViewSet):
    """/api/v1/medicines/catalog/?q=…&ingredient=…"""

    serializer_class = CatalogMedicineSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = services.catalog_search(self.request.query_params.get('q', ''))
        ingredient = self.request.query_params.get('ingredient')
        if ingredient:
            qs = qs.filter(active_ingredient__iexact=ingredient.strip())
        return qs


class MedicinePricesView(APIView):
    """/api/v1/medicine-prices/?medicine=<catalog id> — offers in the user's city with history."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        _city_or_400(request.user)
        medicine_id = request.query_params.get('medicine', '')
        if not medicine_id.isdigit():
            raise ValidationError({'medicine': gettext('Give a catalogue medicine id.')})
        medicine = get_object_or_404(CatalogMedicine, pk=int(medicine_id), is_active=True)
        offers = services.medicine_prices(request.user, medicine)
        return Response({'medicine': CatalogMedicineSerializer(medicine).data, 'city': request.user.city.name,
                         'results': OfferWithHistorySerializer(offers, many=True).data})


class ComparisonView(APIView):
    """/api/v1/medicine-comparison/?ingredient=… or ?medicine=<id>"""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        medicine = None
        medicine_id = request.query_params.get('medicine', '')
        if medicine_id:
            if not medicine_id.isdigit():
                raise ValidationError({'medicine': gettext('Must be a catalogue medicine id.')})
            medicine = get_object_or_404(CatalogMedicine, pk=int(medicine_id), is_active=True)
        ingredient = request.query_params.get('ingredient', '')
        if not medicine and not ingredient.strip():
            raise ValidationError({'ingredient': gettext('Give an active ingredient or a medicine id.')})
        result = services.comparison(request.user, ingredient=ingredient, medicine=medicine)
        return Response({
            'ingredient': result['ingredient'],
            'note': result['note'],
            'interchangeable': None,  # never decided by MY HEALTH
            'groups': [{
                'strength': g['strength'], 'form': g['form'],
                'products': [{
                    **CatalogMedicineSerializer(row['product']).data,
                    'is_reference': row['is_reference'],
                    'prices': [{'currency': p['currency'], 'min_price': float(p['min_price']),
                                'pharmacies': p['pharmacies'], 'available_at': p['available']}
                               for p in row['prices']],
                } for row in g['items']],
            } for g in result['groups']],
        })


class FavoriteViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin,
                      viewsets.GenericViewSet):
    """/api/v1/favorites/ — POST {"pharmacy_id": …} (a pharmacy of your city); DELETE /{id}/."""

    serializer_class = FavoriteSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return FavoritePharmacy.objects.filter(user=self.request.user).select_related('pharmacy__source',
                                                                                      'pharmacy__city')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        _city_or_400(request.user)
        try:
            pharmacy = services.get_pharmacy(request.user, serializer.validated_data['pharmacy_id'])
        except Pharmacy.DoesNotExist:
            raise NotFound(gettext('No such pharmacy in your city.'))
        favorite, created = FavoritePharmacy.objects.get_or_create(user=request.user, pharmacy=pharmacy)
        return Response(self.get_serializer(favorite).data,
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
