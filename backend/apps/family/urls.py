from django.urls import path

from . import views

app_name = 'family'

urlpatterns = [
    path('app/family/', views.dashboard, name='dashboard'),
    path('app/family/members/add/', views.member_add, name='add'),
    path('app/family/members/<int:pk>/', views.member_detail, name='member'),
    path('app/family/members/<int:pk>/edit/', views.member_edit, name='edit'),
    path('app/family/members/<int:pk>/archive/', views.member_archive, name='archive'),
    path('app/family/members/<int:pk>/restore/', views.member_restore, name='restore'),
    path('app/family/members/<int:pk>/photo/', views.member_photo, name='photo'),
    path('app/family/members/<int:pk>/access/', views.member_access, name='access'),
    path('app/family/archived/', views.archived, name='archived'),
    path('app/family/switch/', views.switch, name='switch'),
    path('app/family/invitations/', views.invitations, name='invitations'),
    path('app/family/invite/<str:token>/', views.invite, name='invite'),
    path('app/family/sharing/', views.sharing, name='sharing'),
]
