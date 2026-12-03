"""Health Analytics — registered in family MEDICAL_NAMESPACES ('analytics')."""

from django.urls import path

from . import views

app_name = 'analytics'

urlpatterns = [
    path('app/analytics/', views.dashboard, name='dashboard'),
    path('app/analytics/blood-pressure/', views.blood_pressure, name='blood_pressure'),
    path('app/analytics/sleep/', views.sleep, name='sleep'),
    path('app/analytics/medications/', views.medications, name='medications'),
    path('app/analytics/labs/', views.labs, name='labs'),
    path('app/analytics/prescriptions/', views.prescriptions, name='prescriptions'),
    path('app/analytics/appointments/', views.appointments, name='appointments'),
    path('app/analytics/report/', views.report_builder, name='report'),
    path('app/analytics/report/pdf/', views.report_pdf, name='report_pdf'),
    path('app/analytics/export/<slug:dataset>.csv', views.export_csv, name='export_csv'),
]
