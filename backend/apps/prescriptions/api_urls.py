from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'prescriptions_api'

router = DefaultRouter()
router.include_root_view = False
router.register('', api_views.PrescriptionViewSet, basename='prescription')

urlpatterns = [path('', include(router.urls))]
