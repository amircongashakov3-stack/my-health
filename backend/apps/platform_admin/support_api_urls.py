from django.urls import path

from . import api

app_name = 'support_api'

urlpatterns = [
    path('tickets/', api.my_tickets, name='tickets'),
    path('tickets/<str:reference>/', api.my_ticket, name='ticket'),
]
