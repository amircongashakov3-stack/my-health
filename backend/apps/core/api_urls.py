from django.urls import path

from . import api

app_name = 'api'

urlpatterns = [
    path('status/', api.StatusView.as_view(), name='status'),
]
