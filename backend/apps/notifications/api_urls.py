from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'notifications_api'

router = DefaultRouter()
router.include_root_view = False
router.register('notification-center', api_views.NotificationCenterViewSet, basename='center')

urlpatterns = [path('', include(router.urls))]
