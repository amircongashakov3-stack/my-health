from django.urls import path

from . import views

app_name = 'notifications'

urlpatterns = [
    path('app/notifications/', views.notification_list, name='list'),
    path('app/notifications/settings/', views.notification_settings, name='settings'),
    path('app/notifications/read-all/', views.read_all, name='read_all'),
    path('app/notifications/<int:pk>/open/', views.notification_open, name='open'),
    path('app/notifications/<int:pk>/mark/', views.notification_mark, name='mark'),
    path('app/notifications/<int:pk>/dismiss/', views.notification_dismiss, name='dismiss'),
]
