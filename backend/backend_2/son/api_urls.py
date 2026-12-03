from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'sleep_api'

router = DefaultRouter()
router.include_root_view = False
router.register('records', api_views.ZapisiSnaViewSet, basename='record')

urlpatterns = [
    path('recommendation/', api_views.RekomendaciyaAPI.as_view(), name='recommendation'),
    path('summary/', api_views.SvodkaAPI.as_view(), name='summary'),
    path('analytics/', api_views.StatistikaAPI.as_view(), name='analytics'),
    path('preferences/', api_views.NastroykiSnaAPI.as_view(), name='preferences'),
    path('', include(router.urls)),
]
