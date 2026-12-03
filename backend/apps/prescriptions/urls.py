from django.urls import path

from . import views

app_name = 'prescriptions'

urlpatterns = [
    path('app/prescriptions/', views.prescription_list, name='list'),
    path('app/prescriptions/scan/', views.scan, name='scan'),
    path('app/prescriptions/new/', views.new_manual, name='new'),
    path('app/prescriptions/<int:pk>/', views.detail, name='detail'),
    path('app/prescriptions/<int:pk>/review/', views.review, name='review'),
    path('app/prescriptions/<int:pk>/delete/', views.delete, name='delete'),
    path('app/prescriptions/<int:pk>/document/', views.document_file, name='document'),
    path('app/prescriptions/<int:pk>/document/delete/', views.delete_document,
         name='document_delete'),
    path('app/prescriptions/<int:pk>/document/page/<int:page>/', views.document_preview,
         name='document_page'),
]
