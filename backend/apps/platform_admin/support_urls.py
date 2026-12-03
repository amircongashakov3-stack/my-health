from django.urls import path

from . import support_views

app_name = 'support'

urlpatterns = [
    path('app/support/', support_views.support_list, name='list'),
    path('app/support/report-directory/', support_views.report_directory, name='report_directory'),
    path('app/support/<str:reference>/', support_views.support_detail, name='detail'),
]
