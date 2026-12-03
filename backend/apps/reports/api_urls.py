from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import api_views

app_name = 'reports_api'

router = DefaultRouter()
router.include_root_view = False
router.register('lab-reports', api_views.LabReportViewSet, basename='lab-report')
router.register('analytes', api_views.AnalyteViewSet, basename='analyte')

urlpatterns = [
    path('lab-results/', api_views.LabResultListView.as_view(), name='lab-results'),
    path('lab-results/pending-grouping/', api_views.PendingGroupingView.as_view(), name='lab-results-pending'),
    path('lab-results/<int:pk>/group/', api_views.GroupResultView.as_view(), name='lab-result-group'),
    path('lab-results/<int:pk>/ungroup/', api_views.GroupResultView.as_view(), {'ungroup': True},
         name='lab-result-ungroup'),
    path('', include(router.urls)),
]
