from django.urls import path

from . import views

app_name = 'reminders'

urlpatterns = [
    path('app/reminders/', views.today, name='today'),
    path('app/reminders/history/', views.history, name='history'),
    path('app/reminders/notifications/', views.notifications, name='notifications'),
    path('app/reminders/notifications/read/', views.notifications_read, name='notifications_read'),
    path('app/reminders/notifications/<int:pk>/open/', views.notification_open, name='notification_open'),
    path('app/reminders/dose/<int:pk>/<slug:action>/', views.dose_action, name='dose_action'),
]
