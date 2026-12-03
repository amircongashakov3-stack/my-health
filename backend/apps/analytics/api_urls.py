"""Health Analytics API — registered in family MEDICAL_NAMESPACES ('analytics_api')."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'analytics_api'

router = DefaultRouter()
router.include_root_view = False
router.register('', api_views.AnalyticsViewSet, basename='analytics')

urlpatterns = [path('', include(router.urls))]
