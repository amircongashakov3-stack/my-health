"""Мягкое и жёсткое удаление.

delete() не стирает строку, а ставит дату удаления (запись попадает в корзину).
udalit_navsegda() стирает строку из базы. Удаление аккаунта (CASCADE) всегда стирает данные.
"""

from django.db import models
from django.utils import timezone


class MyagkoeUdalenieQuerySet(models.QuerySet):
    def aktivnye(self):
        return self.filter(udaleno_v__isnull=True)

    def udalennye(self):
        return self.filter(udaleno_v__isnull=False)

    def delete(self):
        return self.update(udaleno_v=timezone.now())

    def udalit_navsegda(self):
        return super().delete()


class MyagkoeUdalenieModel(models.Model):
    udaleno_v = models.DateTimeField(null=True, blank=True, editable=False, db_index=True)

    class Meta:
        abstract = True

    @property
    def v_korzine(self):
        return self.udaleno_v is not None

    def delete(self, using=None, keep_parents=False):
        self.udaleno_v = timezone.now()
        self.save(update_fields=['udaleno_v'])

    def udalit_navsegda(self, using=None, keep_parents=False):
        return super().delete(using=using, keep_parents=keep_parents)

    def vosstanovit(self):
        self.udaleno_v = None
        self.save(update_fields=['udaleno_v'])
