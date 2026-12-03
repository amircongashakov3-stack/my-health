from django.urls import path

from . import views

app_name = 'doctors'

urlpatterns = [
    path('app/doctors/', views.doctor_list, name='list'),
    path('app/doctors/<int:pk>/', views.doctor_detail, name='doctor'),
    path('app/doctors/<int:pk>/photo/', views.doctor_photo, name='photo'),
    path('app/clinics/', views.clinic_list, name='clinics'),
    path('app/clinics/map/', views.clinic_map, name='clinic_map'),
    path('app/clinics/<int:pk>/', views.clinic_detail, name='clinic'),
    path('app/specialties/', views.specialty_list, name='specialties'),
    path('app/reviews/<int:pk>/report/', views.review_report, name='review_report'),
]
