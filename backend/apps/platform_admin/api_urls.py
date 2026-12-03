from django.urls import path

from . import api

app_name = 'management_api'

urlpatterns = [
    path('overview/', api.overview, name='overview'),
    path('users/', api.users, name='users'),
    path('users/<int:pk>/', api.user, name='user'),
    path('users/<int:pk>/<str:action>/', api.user_action, name='user-action'),
    path('roles/', api.roles, name='roles'),
    path('provider-applications/', api.applications, name='applications'),
    path('provider-applications/<int:pk>/decide/', api.application_decide, name='application-decide'),
    path('doctors/', api.doctors, name='doctors'),
    path('clinics/', api.clinics, name='clinics'),
    path('doctors/<int:pk>/<str:action>/', api.provider_action, {'kind': 'doctors'}, name='doctor-action'),
    path('clinics/<int:pk>/<str:action>/', api.provider_action, {'kind': 'clinics'}, name='clinic-action'),
    path('pharmacies/', api.pharmacies, name='pharmacies'),
    path('pharmacies/<int:pk>/visibility/', api.pharmacy_visibility, name='pharmacy-visibility'),
    path('geography/<str:kind>/', api.geography, name='geography'),
    path('geography/<str:kind>/<int:pk>/active/', api.geography_active, name='geography-active'),
    path('tickets/', api.tickets, name='tickets'),
    path('tickets/<str:reference>/', api.ticket, name='ticket'),
    path('tickets/<str:reference>/<str:action>/', api.ticket, name='ticket-action'),
    path('reviews/', api.reviews, name='reviews'),
    path('reviews/<int:pk>/decide/', api.review_decide, name='review-decide'),
    path('notifications/', api.notifications, name='notifications'),
    path('notifications/retry/', api.notifications_retry, name='notifications-retry'),
    path('announcements/', api.announcements, name='announcements'),
    path('announcements/<int:pk>/publish/', api.announcement_publish, name='announcement-publish'),
    path('ai/', api.ai, name='ai'),
    path('audit/', api.audit, name='audit'),
    path('system/', api.system_health, name='system'),
    path('feature-flags/', api.feature_flags, name='feature-flags'),
    path('feature-flags/<str:key>/', api.feature_flags, name='feature-flag'),
]
