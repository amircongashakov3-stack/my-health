from django.db import models

from .deletion import MyagkoeUdalenieQuerySet


class ZapisSnaQuerySet(MyagkoeUdalenieQuerySet):
    def polzovatelya(self, profil):
        return self.filter(user=profil)

    def za_period(self, nachalo, konec):
        return self.filter(local_date__gte=nachalo, local_date__lte=konec)

    def osnovnoy_son(self):
        return self.filter(sleep_type='main')

    def dnevnoy_son(self):
        return self.filter(sleep_type='nap')

    def peresekayutsya(self, nachalo, konec):
        return self.filter(sleep_start__lt=konec, woke_at__gt=nachalo)


class AktivnyeZapisiManager(models.Manager.from_queryset(ZapisSnaQuerySet)):
    def get_queryset(self):
        return super().get_queryset().aktivnye()
