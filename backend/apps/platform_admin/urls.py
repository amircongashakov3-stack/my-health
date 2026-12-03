from django.urls import path

from . import views

app_name = 'management'

urlpatterns = [
    path('management/', views.dashboard, name='dashboard'),
    path('management/search/', views.search, name='search'),
    path('management/users/', views.users, name='users'),
    path('management/users/<int:pk>/', views.user_detail, name='user'),
    path('management/users/<int:pk>/action/', views.user_action, name='user_action'),
    path('management/roles/', views.roles, name='roles'),
    path('management/providers/applications/', views.applications, name='applications'),
    path('management/providers/applications/<int:pk>/', views.application, name='application'),
    path('management/providers/doctors/', views.doctors, name='doctors'),
    path('management/providers/doctors/<int:pk>/', views.doctor, name='doctor'),
    path('management/providers/clinics/', views.clinics, name='clinics'),
    path('management/providers/clinics/<int:pk>/', views.clinic, name='clinic'),
    path('management/moderation/', views.moderation, name='moderation'),
    path('management/pharmacies/', views.pharmacies, name='pharmacies'),
    path('management/catalog/', views.catalog, name='catalog'),
    path('management/geography/', views.geography, name='geography'),
    path('management/tickets/', views.tickets, name='tickets'),
    path('management/tickets/<str:reference>/', views.ticket, name='ticket'),
    path('management/announcements/', views.announcements, name='announcements'),
    path('management/announcements/new/', views.announcement, name='announcement_new'),
    path('management/announcements/<int:pk>/', views.announcement, name='announcement'),
    path('management/notifications/', views.notifications, name='notifications'),
    path('management/ai/', views.ai, name='ai'),
    path('management/analytics/', views.analytics, name='analytics'),
    path('management/audit/', views.audit, name='audit'),
    path('management/audit/export.csv', views.audit_export, name='audit_export'),
    path('management/system/', views.system, name='system'),
    path('management/translations/', views.translations, name='translations'),
]
