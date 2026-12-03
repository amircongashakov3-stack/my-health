from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'health_api'

router = DefaultRouter()
router.include_root_view = False
router.register('measurements', api_views.MeasurementViewSet, basename='measurement')

urlpatterns = [
    path('profile/', api_views.HealthProfileAPIView.as_view(), name='profile'),
    path('history/', api_views.MeasurementHistoryAPIView.as_view(), name='history'),
    path('stats/', api_views.HealthStatsAPIView.as_view(), name='stats'),
    path('', include(router.urls)),
]
