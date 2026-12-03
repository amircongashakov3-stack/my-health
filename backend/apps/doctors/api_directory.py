from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'doctors_api'

router = DefaultRouter()
router.include_root_view = False
router.register('specialties', api_views.SpecialtyViewSet, basename='specialty')
router.register('doctors', api_views.DoctorViewSet, basename='doctor')
router.register('clinics', api_views.ClinicViewSet, basename='clinic')
router.register('reviews', api_views.ReviewViewSet, basename='review')

urlpatterns = [path('', include(router.urls))]
