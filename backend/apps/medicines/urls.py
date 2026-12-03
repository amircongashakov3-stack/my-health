from django.urls import path

from . import views

app_name = 'medicines'

urlpatterns = [
    path('app/medicines/', views.medication_list, name='list'),
    path('app/medicines/add/', views.medication_add, name='add'),
    path('app/medicines/inventory/', views.inventory, name='inventory'),
    path('app/medicines/<int:pk>/', views.medication_detail, name='detail'),
    path('app/medicines/<int:pk>/edit/', views.medication_edit, name='edit'),
    path('app/medicines/<int:pk>/status/', views.medication_status, name='status'),
    path('app/medicines/<int:pk>/delete/', views.medication_delete, name='delete'),
    path('app/medicines/<int:pk>/schedule/', views.schedule, name='schedule'),
    path('app/medicines/<int:pk>/schedule/<int:sid>/', views.schedule_edit, name='schedule_edit'),
    path('app/medicines/<int:pk>/schedule/<int:sid>/delete/', views.schedule_delete,
         name='schedule_delete'),
]
