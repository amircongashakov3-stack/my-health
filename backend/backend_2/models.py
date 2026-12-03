from django.db import models


class KodPodtverzhdeniya(models.Model):
    """Одноразовый код из письма. Хранится только HMAC кода, сам код в базе не лежит."""

    class Cel(models.TextChoices):
        REGISTRACIYA = 'register', 'Registration'
        SBROS_PAROLYA = 'reset', 'Password reset'

    email = models.EmailField(db_index=True)
    cel = models.CharField(max_length=10, choices=Cel.choices)
    kod_hash = models.CharField(max_length=64)
    sozdan = models.DateTimeField(auto_now_add=True)
    istekaet = models.DateTimeField()
    popytki = models.PositiveSmallIntegerField(default=0)
    ispolzovan = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-sozdan']
        indexes = [models.Index(fields=['email', 'cel', 'sozdan'], name='kod_email_cel_idx')]

    def __str__(self):
        return f'{self.get_cel_display()} {self.email}'
