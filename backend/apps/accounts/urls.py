from django.urls import path

from backend_2 import authentication

from . import mfa_views

app_name = 'accounts'

urlpatterns = [
    path('accounts/register/', authentication.Registraciya.as_view(), name='register'),
    path('accounts/register/verify/', authentication.PodtverzhdenieRegistracii.as_view(), name='register_verify'),
    path('accounts/password-reset/code/', authentication.SbrosParolyaPoKodu.as_view(), name='password_reset_code'),
    path('accounts/login/', authentication.VhodPolzovatelya.as_view(), name='login'),
    path('accounts/logout/', authentication.VyhodPolzovatelya.as_view(), name='logout'),
    path('accounts/password-reset/', authentication.ZaprosSbrosaParolya.as_view(),
         name='password_reset'),
    path('accounts/password-reset/sent/', authentication.SbrosParolyaOtpravlen.as_view(),
         name='password_reset_done'),
    path('accounts/reset/<uidb64>/<token>/', authentication.NovyParol.as_view(),
         name='password_reset_confirm'),
    path('accounts/reset/complete/', authentication.SbrosParolyaZavershen.as_view(),
         name='password_reset_complete'),
    path('accounts/mfa/verify/', mfa_views.verify, name='mfa_verify'),
    path('accounts/mfa/setup/', mfa_views.setup, name='mfa_setup'),
    path('app/profile/', authentication.ProfilPolzovatelya.as_view(), name='profile'),
    path('app/settings/', authentication.NastroykiAkkaunta.as_view(), name='settings'),
]
