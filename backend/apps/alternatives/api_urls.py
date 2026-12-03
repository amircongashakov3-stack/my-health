from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'alternatives_api'

router = DefaultRouter()
router.include_root_view = False
router.register('medicine-products', api_views.ProductViewSet, basename='medicine-product')
router.register('active-ingredients', api_views.IngredientViewSet, basename='active-ingredient')
router.register('medicine-sources', api_views.SourceViewSet, basename='medicine-source')
router.register('my-product-links', api_views.ProductLinkViewSet, basename='product-link')
router.register('saved-comparisons', api_views.SavedComparisonViewSet, basename='saved-comparison')

urlpatterns = [path('', include(router.urls))]
