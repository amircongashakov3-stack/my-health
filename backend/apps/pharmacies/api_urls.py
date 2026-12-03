from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'pharmacies_api'

router = DefaultRouter()
router.include_root_view = False
router.register('pharmacies', api_views.PharmacyViewSet, basename='pharmacy')
router.register('medicines/catalog', api_views.CatalogViewSet, basename='catalog')
router.register('favorites', api_views.FavoriteViewSet, basename='favorite')

urlpatterns = [
    path('medicine-prices/', api_views.MedicinePricesView.as_view(), name='medicine-prices'),
    path('medicine-comparison/', api_views.ComparisonView.as_view(), name='medicine-comparison'),
    path('', include(router.urls)),
]
