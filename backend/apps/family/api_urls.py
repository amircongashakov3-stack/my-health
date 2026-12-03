from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'family_api'

router = DefaultRouter()
router.include_root_view = False
router.register('members', api_views.MemberViewSet, basename='member')
router.register('invitations', api_views.InvitationViewSet, basename='invitation')
router.register('access', api_views.AccessViewSet, basename='access')

urlpatterns = [path('', include(router.urls))]
