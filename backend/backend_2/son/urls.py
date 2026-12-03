from django.urls import path

from . import cbv, fbv

app_name = 'sleep'

urlpatterns = [
    path('app/sleep/', fbv.panel_sna, name='dashboard'),
    path('app/sleep/settings/', fbv.nastroyki_sna, name='settings'),
    path('app/sleep/records/', cbv.SpisokZapiseySna.as_view(), name='records'),
    path('app/sleep/records/add/', cbv.SozdanieZapisiSna.as_view(), name='record_add'),
    path('app/sleep/records/<int:pk>/', cbv.DetaliZapisiSna.as_view(), name='record_detail'),
    path('app/sleep/records/<int:pk>/edit/', cbv.IzmenenieZapisiSna.as_view(), name='record_edit'),
    path('app/sleep/records/<int:pk>/delete/', cbv.UdalenieZapisiSna.as_view(), name='record_delete'),
    path('app/sleep/trash/', cbv.KorzinaSna.as_view(), name='trash'),
    path('app/sleep/trash/<int:pk>/restore/', fbv.vosstanovit_zapis, name='record_restore'),
    path('app/sleep/trash/<int:pk>/delete-forever/', fbv.udalit_zapis_navsegda, name='record_delete_forever'),
]
