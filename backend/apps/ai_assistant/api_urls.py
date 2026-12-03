"""AI Health Assistant API — registered in family MEDICAL_NAMESPACES ('assistant_api')."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'assistant_api'

router = DefaultRouter()
router.include_root_view = False
router.register('conversations', api_views.ConversationViewSet, basename='conversation')
router.register('', api_views.AssistantViewSet, basename='assistant')

urlpatterns = [path('', include(router.urls))]
