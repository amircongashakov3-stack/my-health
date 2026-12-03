from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path('app/lab-reports/', views.report_list, name='list'),
    path('app/lab-reports/upload/', views.scan, name='scan'),
    path('app/lab-reports/new/', views.new_manual, name='new'),
    path('app/lab-reports/compare/', views.compare, name='compare'),
    path('app/lab-reports/tests/', views.analyte_list, name='analytes'),
    path('app/lab-reports/tests/<int:pk>/', views.analyte_detail, name='analyte'),
    path('app/lab-reports/tests/<int:pk>/merge/', views.analyte_merge, name='analyte_merge'),
    path('app/lab-reports/tests/<int:pk>/merges/<int:merge_pk>/undo/', views.analyte_unmerge,
         name='analyte_unmerge'),
    path('app/lab-reports/<int:pk>/', views.detail, name='detail'),
    path('app/lab-reports/<int:pk>/review/', views.review, name='review'),
    path('app/lab-reports/<int:pk>/explain/', views.explain, name='explain'),
    path('app/lab-reports/<int:pk>/explain/<int:result_id>/', views.explanation_match, name='explanation_match'),
    path('app/lab-reports/<int:pk>/group/', views.group_result, name='group'),
    path('app/lab-reports/<int:pk>/group/<int:result_id>/remove/', views.ungroup_result, name='ungroup'),
    path('app/lab-reports/<int:pk>/delete/', views.delete, name='delete'),
    path('app/lab-reports/<int:pk>/document/', views.document_file, name='document'),
    path('app/lab-reports/<int:pk>/document/delete/', views.document_delete, name='document_delete'),
    path('app/lab-reports/<int:pk>/document/page/<int:page>/', views.document_page, name='document_page'),
]
