"""Коды подтверждения по e-mail: регистрация и сброс пароля.

Код — 6 цифр, живёт 10 минут, 5 попыток ввода, новый код не чаще раза в минуту и не больше 5 в час.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from django.utils.translation import gettext

from .models import KodPodtverzhdeniya

logger = logging.getLogger(__name__)

ZHIZN_KODA = timedelta(minutes=10)
MAX_POPYTOK = 5
PAUZA = timedelta(seconds=60)
MAX_V_CHAS = 5


class OshibkaKoda(Exception):
    pass


def _hash(email, cel, kod):
    tekst = f'{cel}:{email.lower()}:{kod}'.encode()
    return hmac.new(settings.SECRET_KEY.encode(), tekst, hashlib.sha256).hexdigest()


def proverit_limity(email, cel, seychas=None):
    seychas = seychas or timezone.now()
    vyborka = KodPodtverzhdeniya.objects.filter(email__iexact=email, cel=cel)
    if vyborka.filter(sozdan__gt=seychas - PAUZA).exists():
        raise OshibkaKoda(gettext('A code was sent less than a minute ago. Please wait before asking for a new one.'))
    if vyborka.filter(sozdan__gt=seychas - timedelta(hours=1)).count() >= MAX_V_CHAS:
        raise OshibkaKoda(gettext('Too many codes requested. Please try again in an hour.'))


def novyy_kod(email, cel):
    """Создаёт код (старые коды этой цели становятся недействительными) и возвращает его."""
    seychas = timezone.now()
    KodPodtverzhdeniya.objects.filter(email__iexact=email, cel=cel, ispolzovan__isnull=True).update(ispolzovan=seychas)
    kod = f'{secrets.randbelow(10 ** 6):06d}'
    KodPodtverzhdeniya.objects.create(email=email.lower(), cel=cel, kod_hash=_hash(email, cel, kod),
                                      istekaet=seychas + ZHIZN_KODA)
    return kod


def otpravit_kod_registracii(email, imya=''):
    proverit_limity(email, KodPodtverzhdeniya.Cel.REGISTRACIYA)
    kod = novyy_kod(email, KodPodtverzhdeniya.Cel.REGISTRACIYA)
    tema = gettext('Your MY HEALTH confirmation code: {kod}').format(kod=kod)
    tekst = gettext('Hello{imya},\n\nyour code to confirm the email address for MY HEALTH is:\n\n    {kod}\n\n'
                    'The code is valid for 10 minutes. If you did not create an account, ignore this email.\n\n'
                    '— MY HEALTH').format(imya=f' {imya}' if imya else '', kod=kod)
    try:
        send_mail(tema, tekst, None, [email], fail_silently=False)
    except Exception as oshibka:
        logger.error('Confirmation email could not be sent (%s)', type(oshibka).__name__)
        raise OshibkaKoda(gettext('The email could not be sent. Please try again later.')) from None


def proverit_kod(email, cel, kod):
    """True, если код верный. Каждая неверная попытка считается; после 5 код сгорает."""
    zapis = (KodPodtverzhdeniya.objects.filter(email__iexact=email, cel=cel, ispolzovan__isnull=True,
                                               istekaet__gt=timezone.now()).first())
    if zapis is None or zapis.popytki >= MAX_POPYTOK:
        raise OshibkaKoda(gettext('The code has expired. Request a new code.'))
    if not hmac.compare_digest(zapis.kod_hash, _hash(email, cel, (kod or '').strip())):
        zapis.popytki += 1
        zapis.save(update_fields=['popytki'])
        ostalos = MAX_POPYTOK - zapis.popytki
        if ostalos <= 0:
            raise OshibkaKoda(gettext('Too many wrong codes. Request a new code.'))
        raise OshibkaKoda(gettext('Wrong code. Attempts left: {n}.').format(n=ostalos))
    zapis.ispolzovan = timezone.now()
    zapis.save(update_fields=['ispolzovan'])
    return True
