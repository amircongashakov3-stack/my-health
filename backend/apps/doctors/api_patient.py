"""Patient API — registered in family MEDICAL_NAMESPACES ('appointments_api')."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'appointments_api'

router = DefaultRouter()
router.include_root_view = False
router.register('appointments', api_views.AppointmentViewSet, basename='appointment')
router.register('conversations', api_views.ConversationViewSet, basename='conversation')

urlpatterns = [path('', include(router.urls))]
