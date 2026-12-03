from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'provider_api'

router = DefaultRouter()
router.include_root_view = False
router.register('appointments', api_views.ProviderAppointmentViewSet, basename='appointment')
router.register('conversations', api_views.ProviderConversationViewSet, basename='conversation')
router.register('profile', api_views.ProviderProfileViewSet, basename='profile')

urlpatterns = [path('', include(router.urls))]
