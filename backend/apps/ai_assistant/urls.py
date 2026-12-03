"""AI Health Assistant — registered in family MEDICAL_NAMESPACES ('assistant')."""

from django.urls import path

from . import views

app_name = 'assistant'

urlpatterns = [
    path('app/assistant/', views.home, name='home'),
    path('app/assistant/new/', views.new, name='new'),
    path('app/assistant/archived/', views.archived, name='archived'),
    path('app/assistant/<int:pk>/', views.chat, name='chat'),
    path('app/assistant/<int:pk>/rename/', views.rename, name='rename'),
    path('app/assistant/<int:pk>/archive/', views.archive, name='archive'),
    path('app/assistant/<int:pk>/delete/', views.delete, name='delete'),
]
