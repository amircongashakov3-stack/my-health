from django.urls import path

from . import views

app_name = 'health'

urlpatterns = [
    path('app/my-health/', views.overview, name='overview'),
    path('app/my-health/profile/', views.health_profile, name='profile'),
    path('app/my-health/measurements/', views.measurement_list, name='measurements'),
    path('app/my-health/measurements/add/', views.measurement_create, name='measurement_add'),
    path('app/my-health/measurements/<int:pk>/edit/', views.measurement_edit,
         name='measurement_edit'),
    path('app/my-health/measurements/<int:pk>/delete/', views.measurement_delete,
         name='measurement_delete'),
    path('app/my-health/measurements/<int:ref>/history/', views.measurement_history,
         name='measurement_history'),
]
