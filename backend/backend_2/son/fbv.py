"""Function-Based Views раздела «Сон и восстановление»."""

import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from backend_2.permissions import poluchit_svoy_obekt

from . import rekomendacii as rek
from . import servisy
from .forms import FormaPlanaSna
from .models import ZapisSna


@login_required
def panel_sna(zapros):
    profil = zapros.user
    svodka = servisy.svodka(profil)
    segodnya = rek.segodnya(profil)
    statistika = servisy.statistika(profil, segodnya - datetime.timedelta(days=29), segodnya)
    rekomendaciya = svodka['rec']
    return render(zapros, 'sleep/dashboard.html', {
        's': svodka,
        'stats': statistika,
        'chart_payload': servisy.dannye_grafikov(statistika),
        'tips': servisy.sovety(profil, svodka['plan'], rekomendaciya, statistika),
        'disclaimer': servisy.PREDUPREZHDENIE,
        'recent': ZapisSna.objects.polzovatelya(profil)[:7],
        'v_korzine': ZapisSna.vse_zapisi.polzovatelya(profil).udalennye().count(),
        'body': servisy.rost_i_ves(profil),
        'sources': [rek.ISTOCHNIKI[kod] for kod in rekomendaciya.sources] if rekomendaciya else [],
    })


@login_required
def nastroyki_sna(zapros):
    profil = zapros.user
    plan = servisy.poluchit_plan(profil)
    rekomendaciya = rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(profil))
    if zapros.method == 'POST':
        forma = FormaPlanaSna(zapros.POST, instance=plan, rec=rekomendaciya)
        if forma.is_valid():
            servisy.sohranit_plan(profil, forma.save(), zapros=zapros, changed=forma.changed_data)
            messages.success(zapros, gettext('Sleep settings saved.'))
            return redirect('sleep:dashboard')
    else:
        forma = FormaPlanaSna(instance=plan, rec=rekomendaciya)
    return render(zapros, 'sleep/settings.html', {
        'form': forma, 'rec': rekomendaciya, 'age': rek.rasschitat_vozrast(profil), 'body': servisy.rost_i_ves(profil),
    })


@login_required
@require_POST
def vosstanovit_zapis(zapros, pk):
    zapis = poluchit_svoy_obekt(zapros, ZapisSna.vse_zapisi.udalennye(), pk)
    try:
        servisy.vosstanovit_zapis(zapros.user, zapis, zapros=zapros)
    except ValidationError as oshibka:
        for tekst in oshibka.messages:
            messages.error(zapros, tekst)
    else:
        messages.success(zapros, gettext('Sleep record restored.'))
    return redirect('sleep:trash')


@login_required
def udalit_zapis_navsegda(zapros, pk):
    zapis = poluchit_svoy_obekt(zapros, ZapisSna.vse_zapisi.udalennye(), pk)
    if zapros.method == 'POST':
        servisy.udalit_zapis_navsegda(zapros.user, zapis, zapros=zapros)
        messages.success(zapros, gettext('Sleep record deleted permanently.'))
        return redirect('sleep:trash')
    return render(zapros, 'sleep/record_delete.html', {'zapis': zapis, 'navsegda': True})
