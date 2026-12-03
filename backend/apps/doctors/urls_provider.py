from django.urls import path

from . import views

app_name = 'provider'

urlpatterns = [
    path('app/provider/', views.provider_home, name='home'),
    path('app/provider/appointments/<int:pk>/<slug:action>/', views.provider_action, name='action'),
    path('app/provider/schedule/', views.provider_schedule, name='schedule'),
    path('app/provider/profile/', views.provider_profile, name='profile'),
    path('app/provider/messages/', views.provider_conversations, name='conversations'),
    path('app/provider/messages/<int:pk>/', views.provider_conversation, name='conversation'),
]
