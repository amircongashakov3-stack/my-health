from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.medicines.api_views import InventoryViewSet, MedicationViewSet

from . import api_views

app_name = 'reminders_api'

router = DefaultRouter()
router.include_root_view = False
router.register('medications', MedicationViewSet, basename='medication')
router.register('schedules', api_views.ScheduleViewSet, basename='schedule')
router.register('inventory', InventoryViewSet, basename='inventory')
router.register('reminders', api_views.DoseViewSet, basename='reminder')
router.register('notifications', api_views.NotificationViewSet, basename='notification')

urlpatterns = [
    path('reminders/today/', api_views.TodayAPIView.as_view(), name='today'),
    path('', include(router.urls)),
]
