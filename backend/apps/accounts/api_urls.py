from django.urls import path

from . import api_views

app_name = 'accounts_api'

urlpatterns = [
    path('register/', api_views.RegisterAPIView.as_view(), name='register'),
    path('me/', api_views.MeAPIView.as_view(), name='me'),
    path('logout/', api_views.LogoutAPIView.as_view(), name='logout'),
    path('countries/', api_views.CountryListAPIView.as_view(), name='countries'),
    path('cities/', api_views.CityListAPIView.as_view(), name='cities'),
]
