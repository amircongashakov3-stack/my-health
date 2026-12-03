"""Class-Based Views дневника сна: ListView, DetailView, CreateView, UpdateView, DeleteView."""

import datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from backend_2.permissions import TolkoSvoiObektyMixin

from . import rekomendacii as rek
from . import servisy
from .forms import FormaZapisiSna
from .models import ZapisSna


class SpisokZapiseySna(TolkoSvoiObektyMixin, ListView):
    model = ZapisSna
    template_name = 'sleep/records.html'
    context_object_name = 'zapisi'
    paginate_by = 20

    def get_context_data(self, **kwargs):
        kontekst = super().get_context_data(**kwargs)
        kontekst['total'] = self.get_queryset().count()
        kontekst['v_korzine'] = ZapisSna.vse_zapisi.polzovatelya(self.request.user).udalennye().count()
        return kontekst


class KorzinaSna(TolkoSvoiObektyMixin, ListView):
    template_name = 'sleep/trash.html'
    context_object_name = 'zapisi'
    paginate_by = 20

    def get_queryset(self):
        return ZapisSna.vse_zapisi.polzovatelya(self.request.user).udalennye().order_by('-udaleno_v')


class DetaliZapisiSna(TolkoSvoiObektyMixin, DetailView):
    model = ZapisSna
    template_name = 'sleep/record_detail.html'
    context_object_name = 'zapis'


class FormaZapisiMixin:
    """Общее для создания и изменения: профиль в форму, проверка на сервере, возврат назад."""

    model = ZapisSna
    form_class = FormaZapisiSna
    template_name = 'sleep/record_form.html'
    context_object_name = 'zapis'
    soobshenie = ''

    def get_form_kwargs(self):
        argumenty = super().get_form_kwargs()
        argumenty['profile'] = self.request.user
        return argumenty

    def get_context_data(self, **kwargs):
        kontekst = super().get_context_data(**kwargs)
        kontekst['next'] = self.request.GET.get('next') or self.request.POST.get('next', '')
        return kontekst

    def form_valid(self, form):
        try:
            self.object = servisy.sohranit_zapis(self.request.user, form.save(commit=False), zapros=self.request)
        except ValidationError as oshibka:
            for pole, teksty in oshibka.message_dict.items():
                form.add_error(pole if pole in form.fields else None, teksty)
            return self.form_invalid(form)
        messages.success(self.request, self.soobshenie)
        return vernutsya_nazad(self.request)


class SozdanieZapisiSna(TolkoSvoiObektyMixin, FormaZapisiMixin, CreateView):
    def dispatch(self, request, *args, **kwargs):
        self.soobshenie = gettext('Sleep record saved.')
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        nachalnye = {'sleep_type': 'main'}
        tip = self.request.GET.get('type')
        if tip in ZapisSna.Tip.values:
            nachalnye['sleep_type'] = tip
        if self.request.GET.get('last_night'):
            nachalnye.update(predzapolnit_proshluyu_noch(self.request.user))
        return nachalnye


class IzmenenieZapisiSna(TolkoSvoiObektyMixin, FormaZapisiMixin, UpdateView):
    def dispatch(self, request, *args, **kwargs):
        self.soobshenie = gettext('Sleep record updated.')
        return super().dispatch(request, *args, **kwargs)


class UdalenieZapisiSna(TolkoSvoiObektyMixin, DeleteView):
    """Мягкое удаление: запись уходит в корзину (её можно восстановить или удалить навсегда)."""

    model = ZapisSna
    template_name = 'sleep/record_delete.html'
    context_object_name = 'zapis'
    success_url = reverse_lazy('sleep:dashboard')

    def get_context_data(self, **kwargs):
        kontekst = super().get_context_data(**kwargs)
        kontekst['next'] = self.request.GET.get('next', '')
        return kontekst

    def form_valid(self, form):
        servisy.udalit_zapis(self.request.user, self.object, zapros=self.request)
        messages.success(self.request, gettext('Sleep record moved to the trash.'))
        return vernutsya_nazad(self.request)


def vernutsya_nazad(zapros):
    """Возврат только на страницы раздела сна (защита от перенаправления на чужой сайт)."""
    sleduyushaya = zapros.POST.get('next', '')
    return redirect(sleduyushaya if sleduyushaya.startswith('/app/sleep/') else 'sleep:dashboard')


def predzapolnit_proshluyu_noch(profil):
    """Начальные значения «прошлой ночи»: последнее прошедшее утро и цель сна."""
    plan = servisy.poluchit_plan(profil)
    poyas = servisy.chasovoy_poyas(profil)
    segodnya = rek.segodnya(profil)
    raspisanie = rek.raschet_raspisaniya(profil, plan, rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(profil)))
    vremya_podyoma = plan.wake_time or datetime.time(7, 0)
    prosnulsya = rek._vremya_v_poyase(segodnya, vremya_podyoma, poyas)
    if prosnulsya > timezone.now():
        prosnulsya = rek._vremya_v_poyase(segodnya - datetime.timedelta(days=1), vremya_podyoma, poyas)
    minuty = (raspisanie.target_minutes if raspisanie else None) or plan.usual_minutes or 8 * 60
    return {'woke_at': prosnulsya, 'sleep_start': prosnulsya - datetime.timedelta(minutes=minuty)}
