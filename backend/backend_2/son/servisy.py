"""Sleep diary, statistics and general guidance (deterministic; nothing is sent to AI).

Day attribution: a record belongs to the LOCAL DATE ON WHICH THE PERSON WOKE UP, in the profile's
time zone at the time of saving (stored in ``local_date``). A night from Monday 23:00 to Tuesday 07:00
counts for Tuesday; a nap on Tuesday afternoon also counts for Tuesday. Records may not overlap, so
nothing is double-counted. Days without records are "not recorded" — never zero hours.
"""

import cmath
import datetime
import math

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Max, Min, Q, Sum
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import rekomendacii as rek
from .models import PlanSna, ZapisSna

MIN_MINUT = 10
MAX_MINUT = 24 * 60
DOPUSK_BUDUSHEGO = datetime.timedelta(minutes=5)
LIMIT_DNEY = 3 * 366


def chasovoy_poyas(profile):
    from apps.reminders.services import user_tz
    return user_tz(profile)


def poluchit_plan(profile):
    return PlanSna.objects.filter(user=profile).first() or PlanSna(user=profile)


def rost_i_ves(profile):
    """Latest height and weight from My Health (not duplicated in the sleep module)."""
    from apps.health.models import Measurement
    out = {}
    for kind in (Measurement.Kind.HEIGHT, Measurement.Kind.WEIGHT):
        m = Measurement.objects.filter(user=profile, kind=kind).order_by('-measured_at').first()
        out[kind] = m
    return out



def proverit_zapis(profile, sleep_start, woke_at, awake_minutes=0, exclude_pk=None, now=None):
    """Returns {field: message}; empty when valid."""
    now = now or timezone.now()
    errors = {}
    if sleep_start is None or woke_at is None:
        return errors
    if woke_at <= sleep_start:
        errors['woke_at'] = gettext('The wake-up time must be after the time you fell asleep.')
        return errors
    from .models import realnye_minuty
    interval = realnye_minuty(sleep_start, woke_at)
    if interval < MIN_MINUT:
        errors['woke_at'] = gettext('A sleep period must last at least %(n)s minutes.') % {'n': MIN_MINUT}
    elif interval > MAX_MINUT:
        errors['woke_at'] = gettext('A single sleep period cannot be longer than 24 hours. Check the dates.')
    if woke_at > now + DOPUSK_BUDUSHEGO:
        errors['woke_at'] = gettext('The wake-up time cannot be in the future.')
    awake = awake_minutes or 0
    if awake < 0 or awake >= interval:
        errors['awake_minutes'] = gettext('Time awake must be shorter than the whole sleep period.')
    if not errors:
        clash = ZapisSna.objects.polzovatelya(profile).peresekayutsya(sleep_start, woke_at)
        if exclude_pk:
            clash = clash.exclude(pk=exclude_pk)
        other = clash.order_by('sleep_start').first()
        if other is not None:
            tz = chasovoy_poyas(profile)
            errors['sleep_start'] = gettext('This period overlaps another sleep record (%(start)s – %(end)s). '
                                            'Edit that record instead of adding a second one.') % {
                'start': other.sleep_start.astimezone(tz).strftime('%d.%m %H:%M'),
                'end': other.woke_at.astimezone(tz).strftime('%d.%m %H:%M')}
    return errors


def sohranit_zapis(profil, zapis, zapros=None):
    """Проверка на сервере и сохранение (длительность и день считает ZapisSna.save())."""
    oshibki = proverit_zapis(profil, zapis.sleep_start, zapis.woke_at, zapis.awake_minutes, exclude_pk=zapis.pk)
    if oshibki:
        raise ValidationError(oshibki)
    novaya = zapis.pk is None
    zapis.user = profil
    try:
        with transaction.atomic():
            zapis.save()
    except IntegrityError:
        raise ValidationError({'sleep_start': gettext('A sleep record with this start time already exists.')})
    deystvie = AuditLog.Action.SLEEP_RECORD_CREATE if novaya else AuditLog.Action.SLEEP_RECORD_UPDATE
    log_action(deystvie, request=zapros, user=profil, record_id=zapis.pk, sleep_type=zapis.sleep_type)
    return zapis


def udalit_zapis(profil, zapis, zapros=None):
    """Мягкое удаление: запись уходит в корзину и больше не учитывается в статистике."""
    zapis.delete()
    log_action(AuditLog.Action.SLEEP_RECORD_DELETE, request=zapros, user=profil, record_id=zapis.pk, mode='soft')


def vosstanovit_zapis(profil, zapis, zapros=None):
    oshibki = proverit_zapis(profil, zapis.sleep_start, zapis.woke_at, zapis.awake_minutes, exclude_pk=zapis.pk)
    if oshibki:
        raise ValidationError(oshibki)
    zapis.vosstanovit()
    log_action(AuditLog.Action.SLEEP_RECORD_UPDATE, request=zapros, user=profil, record_id=zapis.pk, mode='restore')


def udalit_zapis_navsegda(profil, zapis, zapros=None):
    """Жёсткое удаление из корзины: строка стирается из базы."""
    nomer = zapis.pk
    zapis.udalit_navsegda()
    log_action(AuditLog.Action.SLEEP_RECORD_DELETE, request=zapros, user=profil, record_id=nomer, mode='hard')


def sohranit_plan(profil, plan, zapros=None, changed=()):
    plan.user = profil
    plan.save()
    log_action(AuditLog.Action.SLEEP_PLAN_UPDATE, request=zapros, user=profil, fields=sorted(changed)[:20])
    return plan



def _krugovaya_statistika(minutes_list):
    """(mean minute-of-day, standard deviation in minutes) on a 24-hour circle — handles midnight."""
    if not minutes_list:
        return None, None
    vec = sum(cmath.exp(1j * 2 * math.pi * m / 1440) for m in minutes_list) / len(minutes_list)
    r = min(abs(vec), 1.0)
    mean = (cmath.phase(vec) / (2 * math.pi) * 1440) % 1440
    sd = math.sqrt(max(0.0, -2 * math.log(r))) * 1440 / (2 * math.pi) if r > 0 else None
    return int(round(mean)) % 1440, (int(round(sd)) if sd is not None else None)


def vremya_chchmm(minutes):
    if minutes is None:
        return None
    minutes = int(minutes) % 1440
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def podpis_dlitelnosti(minutes):
    if minutes is None:
        return '—'
    minutes = int(round(minutes))
    h, m = divmod(minutes, 60)
    return gettext('%(h)s h %(m)02d min') % {'h': h, 'm': m} if h else gettext('%(m)s min') % {'m': m}


def statistika(profile, start, end, now=None):
    """Statistics for local dates ``start``..``end`` (inclusive). Every number comes from records."""
    end = min(end, rek.segodnya(profile, now))
    if (end - start).days + 1 > LIMIT_DNEY:
        start = end - datetime.timedelta(days=LIMIT_DNEY - 1)
    tz = chasovoy_poyas(profile)
    period_days = max(0, (end - start).days + 1)
    qs = ZapisSna.objects.polzovatelya(profile).za_period(start, end)
    per_day = {row['local_date']: row for row in qs.values('local_date').annotate(
        total=Sum('duration_minutes'), records=Count('id'),
        naps=Count('id', filter=Q(sleep_type=ZapisSna.Tip.NAP)),
        nap_minutes=Sum('duration_minutes', filter=Q(sleep_type=ZapisSna.Tip.NAP)),
        has_main=Count('id', filter=Q(sleep_type=ZapisSna.Tip.MAIN)),
        quality_day=Avg('quality'))}
    agg = qs.aggregate(quality_avg=Avg('quality'), quality_n=Count('quality'), records=Count('id'),
                       naps=Count('id', filter=Q(sleep_type=ZapisSna.Tip.NAP)),
                       nap_total=Sum('duration_minutes', filter=Q(sleep_type=ZapisSna.Tip.NAP)),
                       shortest=Min('duration_minutes'), longest=Max('duration_minutes'))
    mains = list(qs.filter(sleep_type=ZapisSna.Tip.MAIN).values_list('local_date', 'sleep_start', 'woke_at'))

    totals = [row['total'] for row in per_day.values()]
    classes = {'within': 0, 'below': 0, 'above': 0, 'unknown': 0, 'incomplete': 0}
    days = []
    for i in range(period_days):
        day = start + datetime.timedelta(days=i)
        row = per_day.get(day)
        rec = rek.rekomendaciya_na_datu(profile, day)
        if row and not row['has_main']:
            cls = 'incomplete'
            classes['incomplete'] += 1
        else:
            cls = rek.sravnit_s_normoy(row['total'], rec) if row else None
            if row:
                classes[cls or 'unknown'] += 1
        days.append({'date': day, 'minutes': row['total'] if row else None, 'class': cls,
                     'quality': round(row['quality_day'], 1) if row and row['quality_day'] is not None else None,
                     'naps': row['naps'] if row else 0,
                     'rec_min': rec.min_minutes if rec else None, 'rec_max': rec.max_minutes if rec else None})

    bed = [(s.astimezone(tz).hour * 60 + s.astimezone(tz).minute) for _, s, _ in mains]
    wake = [(w.astimezone(tz).hour * 60 + w.astimezone(tz).minute) for _, _, w in mains]
    bed_mean, bed_sd = _krugovaya_statistika(bed)
    wake_mean, wake_sd = _krugovaya_statistika(wake)
    by_day_main = {}
    for d, s, w in mains:
        by_day_main.setdefault(d, (s.astimezone(tz), w.astimezone(tz)))

    def bucket(key_fn):
        out = {}
        for d in days:
            if d['minutes'] is None:
                continue
            k = key_fn(d['date'])
            out.setdefault(k, []).append(d['minutes'])
        return [{'start': k.isoformat(), 'avg_minutes': round(sum(v) / len(v)), 'days': len(v)}
                for k, v in sorted(out.items())]

    return {
        'start': start, 'end': end, 'period_days': period_days,
        'recorded_days': len(per_day), 'missing_days': period_days - len(per_day),
        'records': agg['records'],
        'avg_minutes': round(sum(totals) / len(totals)) if totals else None,
        'min_day_minutes': min(totals) if totals else None,
        'max_day_minutes': max(totals) if totals else None,
        'total_minutes': sum(totals) if totals else 0,
        'shortest_record': agg['shortest'], 'longest_record': agg['longest'],
        'within_days': classes['within'], 'below_days': classes['below'], 'above_days': classes['above'],
        'unclassified_days': classes['unknown'], 'incomplete_days': classes['incomplete'],
        'quality_avg': round(agg['quality_avg'], 1) if agg['quality_avg'] is not None else None,
        'quality_n': agg['quality_n'],
        'naps': agg['naps'], 'nap_days': sum(1 for r in per_day.values() if r['naps']),
        'nap_avg_minutes': round(agg['nap_total'] / agg['naps']) if agg['naps'] else None,
        'main_nights': len(mains),
        'bedtime_mean': vremya_chchmm(bed_mean), 'bedtime_sd': bed_sd if len(bed) >= 3 else None,
        'wake_mean': vremya_chchmm(wake_mean), 'wake_sd': wake_sd if len(wake) >= 3 else None,
        'days': days,
        'weekly': bucket(lambda d: d - datetime.timedelta(days=d.weekday())),
        'monthly': bucket(lambda d: d.replace(day=1)),
        'main_times': [{'date': d.isoformat(), 'bed': vremya_chchmm(s.hour * 60 + s.minute),
                        'wake': vremya_chchmm(w.hour * 60 + w.minute)} for d, (s, w) in sorted(by_day_main.items())],
        'timezone': str(tz),
    }


def dannye_grafikov(data):
    """For static/js/sleep-charts.js — recorded values only; missing days stay empty (never 0)."""
    rec_min = next((d['rec_min'] for d in reversed(data['days']) if d['rec_min'] is not None), None)
    rec_max = next((d['rec_max'] for d in reversed(data['days']) if d['rec_min'] is not None), None)
    return {
        'band': {'min': rec_min, 'max': rec_max},
        'daily': [{'x': d['date'].isoformat(), 'v': d['minutes'], 'c': d['class']} for d in data['days']],
        'weekly': [{'x': w['start'], 'v': w['avg_minutes'], 'n': w['days']} for w in data['weekly']],
        'monthly': [{'x': m['start'], 'v': m['avg_minutes'], 'n': m['days']} for m in data['monthly']],
        'quality': [{'x': d['date'].isoformat(), 'v': d['quality']} for d in data['days'] if d['quality'] is not None],
        'bedtime': [{'x': t['date'], 't': t['bed']} for t in data['main_times']],
        'wake': [{'x': t['date'], 't': t['wake']} for t in data['main_times']],
    }



PREDUPREZHDENIE = gettext_lazy('General educational guidance based on public sleep recommendations — not a diagnosis or '
                          'treatment. Meeting a sleep-duration target does not guarantee good health. Talk to a '
                          'doctor about any concern.')
SOVET_VRACHA = gettext_lazy('If you often feel very sleepy during the day, snore loudly, someone notices pauses in your '
                          'breathing, or you keep having trouble falling or staying asleep, ask a qualified health '
                          'professional for an evaluation.')


def sovety(profile, plan, rec, stats=None):
    """List of {'key', 'text'} — general tips, chosen from profile facts and recorded patterns only."""
    tips = []
    add = lambda key, text: tips.append({'key': key, 'text': text})
    if rec is None:
        add('profile', gettext('Add a date of birth to see age-appropriate sleep guidance.'))
        return tips
    if rec.category in ('newborn', 'infant', 'toddler', 'preschool'):
        add('child_total', gettext('For young children, count all sleep in 24 hours, including naps. A regular '
                                   'bedtime routine helps; follow your paediatrician\'s advice.'))
        add('child_safe', gettext('For babies, follow safe-sleep advice from your paediatrician.'))
    else:
        add('regular', gettext('Go to bed and get up at about the same times every day, including weekends.'))
        add('caffeine', gettext('Avoid caffeine (coffee, strong tea, energy drinks) in the afternoon and evening.'))
        add('screens', gettext('Put screens away for a while before bed and keep the bedroom dark, quiet and '
                               'comfortably cool.'))
    if rec.category == 'teen':
        add('teen', gettext('Teenagers need more sleep than adults; early school starts make a regular bedtime '
                            'especially important.'))
    if plan is not None:
        if plan.activity_level in ('low', ''):
            add('activity', gettext('Regular physical activity during the day can support sleep; avoid intense '
                                    'exercise close to bedtime.'))
        elif plan.activity_level == 'high':
            add('activity_high', gettext('After intense training, allow time to wind down before bed.'))
        if plan.work_schedule in ('night', 'rotating'):
            add('shift', gettext('With night or rotating shifts, keep your main sleep period as regular as possible, '
                                 'darken the room for daytime sleep and plan a short nap before a night shift if '
                                 'needed.'))
        if plan.wake_time is None and rec.schedule_supported:
            add('wake', gettext('Set a preferred wake-up time to get a suggested bedtime.'))
    if stats:
        if stats['recorded_days'] < 7:
            add('diary', gettext('Keep a sleep diary for at least one or two weeks — patterns become clearer with '
                                 'more records.'))
        if stats.get('bedtime_sd') is not None and stats['bedtime_sd'] > 60:
            add('irregular', gettext('Your recorded bedtimes vary by more than an hour. A more regular schedule may '
                                     'help.'))
        if stats['recorded_days'] >= 7 and stats['below_days'] > stats['recorded_days'] / 2:
            add('short', gettext('On most recorded days your recorded sleep was below the general recommendation for '
                                 'your age. Consider whether you can give yourself more time for sleep.'))
        if (stats.get('nap_avg_minutes') or 0) > 60 and not rec.includes_naps:
            add('naps', gettext('Long daytime naps can make it harder to fall asleep at night; short naps of '
                                '20–30 minutes are usually easier to combine with night sleep.'))
        if stats.get('quality_avg') is not None and stats['quality_n'] >= 7 and stats['quality_avg'] <= 2:
            add('quality', gettext('You rated your sleep as poor on many days. If this continues, discuss it with '
                                   'a doctor.'))
    add('see_doctor', str(SOVET_VRACHA))
    return tips



def svodka(profile, now=None):
    plan = poluchit_plan(profile)
    age = rek.rasschitat_vozrast(profile, now)
    rec = rek.rekomendaciya_dlya_vozrasta(age)
    last = (ZapisSna.objects.filter(user=profile, sleep_type=ZapisSna.Tip.MAIN).order_by('-woke_at').first()
            or ZapisSna.objects.filter(user=profile).order_by('-woke_at').first())
    last_day_total = None
    if last is not None:
        last_day_total = (ZapisSna.objects.filter(user=profile, local_date=last.local_date)
                          .aggregate(t=Sum('duration_minutes'))['t'])
    target = rek.cel_v_minutah(plan, rec)
    sched = rek.raschet_raspisaniya(profile, plan, rec, now)
    diff = None
    status = rek.sravnit_s_normoy(last_day_total, rec) if last is not None and last.sleep_type == ZapisSna.Tip.MAIN \
        else None
    if status == 'below':
        diff = rec.min_minutes - last_day_total
    elif status == 'above':
        diff = last_day_total - rec.max_minutes
    progress = None
    if target and last_day_total is not None:
        progress = min(100, round(last_day_total * 100 / target))
    return {'plan': plan, 'age': age, 'rec': rec, 'target_minutes': target, 'schedule': sched,
            'last': last, 'last_day_total': last_day_total, 'last_status': status, 'last_diff': diff,
            'progress': progress, 'needs_birth_date': profile.birth_date is None,
            'needs_wake_time': plan.wake_time is None and bool(rec and rec.schedule_supported)}
