from django.urls import path

from . import views

app_name = 'pharmacies'

urlpatterns = [
    path('app/pharmacies/', views.index, name='index'),
    path('app/pharmacies/search/', views.search, name='search'),
    path('app/pharmacies/compare/', views.compare, name='compare'),
    path('app/pharmacies/medicine/<int:pk>/', views.medicine_detail, name='medicine'),
    path('app/pharmacies/<int:pk>/', views.pharmacy_detail, name='detail'),
    path('app/pharmacies/<int:pk>/favorite/', views.favorite, name='favorite'),
]
