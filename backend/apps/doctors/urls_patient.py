"""Patient side — registered in family MEDICAL_NAMESPACES ('appointments')."""

from django.urls import path

from . import views

app_name = 'appointments'

urlpatterns = [
    path('app/appointments/', views.appointment_list, name='list'),
    path('app/appointments/new/', views.appointment_new, name='new'),
    path('app/appointments/<int:pk>/', views.appointment_detail, name='detail'),
    path('app/appointments/<int:pk>/cancel/', views.appointment_cancel, name='cancel'),
    path('app/appointments/<int:pk>/review/', views.appointment_review, name='review'),
    path('app/appointments/<int:pk>/message/', views.appointment_message, name='message'),
    path('app/appointments/messages/', views.conversation_list, name='conversations'),
    path('app/appointments/messages/<int:pk>/', views.conversation_detail, name='conversation'),
]
