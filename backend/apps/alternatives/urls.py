from django.urls import path

from . import views

app_name = 'alternatives'

urlpatterns = [
    path('app/alternatives/', views.dashboard, name='dashboard'),
    path('app/alternatives/search/', views.search, name='search'),
    path('app/alternatives/products/<int:pk>/', views.product_detail, name='product'),
    path('app/alternatives/products/<int:pk>/matches/', views.product_matches, name='matches'),
    path('app/alternatives/products/<int:pk>/offers/', views.product_offers, name='offers'),
    path('app/alternatives/compare/', views.compare_view, name='compare'),
    path('app/alternatives/compare/save/', views.compare_save, name='compare_save'),
    path('app/alternatives/saved/', views.saved_list, name='saved'),
    path('app/alternatives/saved/<int:pk>/', views.saved_detail, name='saved_detail'),
    path('app/alternatives/saved/<int:pk>/delete/', views.saved_delete, name='saved_delete'),
    path('app/alternatives/sources/', views.sources, name='sources'),
    path('app/alternatives/link/', views.link, name='link'),
    path('app/alternatives/links/<int:pk>/reconfirm/', views.link_reconfirm, name='link_reconfirm'),
    path('app/alternatives/links/<int:pk>/delete/', views.link_delete, name='link_delete'),
]
