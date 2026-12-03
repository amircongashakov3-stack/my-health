"""What creates notifications. Medical rules stay in their own modules —
these functions only READ existing records and services (doses from
``apps.reminders``, appointments from ``apps.doctors``…) and never change them.

Text rules
* Medication: never "take it now"/"double the dose"; an unrecorded dose says
  not to take an extra dose to make up for it. Nothing is marked automatically.
* Prescriptions/labs: only "ready for your review" / "could not be read" —
  never medicine names or values from unconfirmed recognition.
* Appointments with DEMO providers say DEMO and that nothing was booked.
* Doctor messages: never the message text.
* ``preview_*`` (external channels) never contains medicine names, lab
  values, doctor names, family member names or message content.
* Stage 14: every text is written in the RECIPIENT's interface language
  (``texts=lambda r: {...}`` is evaluated by ``publish`` inside that
  language). Medicine, doctor and person names are inserted unchanged.
"""

import datetime

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from apps.core.i18n import ldate

from .models import Category, Notification, Priority
from .services import cancel, get_settings, publish, recipients_for, user_tz


def _when(moment, tz, fmt='D j M, H:i'):
    return ldate(moment.astimezone(tz), fmt)


def _for(profile):
    return (gettext(' for {name}').format(name=profile.display_name) if profile.is_family_profile else '')


DETAILS = gettext_lazy('Open MY HEALTH for details.')


# ================================================================== medication (scheduled)

DOSE_SAFETY = gettext_lazy('If you are not sure whether you took it, do not take an extra dose to make up for it — '
                           'ask your doctor or pharmacist. MY HEALTH never marks doses automatically.')


def medication(profile, now=None):
    """Upcoming doses, unrecorded doses, courses ending soon; plus the Stage 5
    dose-time / low-stock / course-completed notifications (mirrored)."""
    from apps.medicines.models import Medication
    from apps.reminders import services as reminders
    from apps.reminders.models import DUE_WINDOW, DoseEvent
    now = now or timezone.now()
    reminders.collect_notifications(profile, now)        # Stage 5 rows → mirrored by signals.legacy_created
    recipients = recipients_for(profile)
    if not recipients:
        return
    tz = reminders.user_tz(profile)
    pending = (DoseEvent.objects.filter(user=profile, status=DoseEvent.Status.PENDING,
                                        medication__status=Medication.Status.ACTIVE)
               .select_related('medication'))
    for recipient in recipients:
        prefs = get_settings(recipient)
        if prefs.dose_lead_minutes:
            window_end = now + datetime.timedelta(minutes=prefs.dose_lead_minutes)
            for d in pending.filter(scheduled_for__gt=now, scheduled_for__lte=window_end, snooze_count=0):
                amount = f'{d.dose_amount.normalize():f} {d.medication.unit_label}'
                publish(category=Category.MEDICATION, kind='dose_upcoming', profile=profile, recipients=[recipient],
                        texts=lambda r, d=d, amount=amount: {
                            'title': gettext('Coming up at {time}: {medicine}{for_whom}').format(
                                time=_when(d.scheduled_for, tz, 'H:i'), medicine=d.medication.display_name,
                                for_whom=_for(profile)),
                            'body': gettext('{amount} planned. Record it on the Reminders page when you take it.').format(
                                amount=amount),
                            'preview_title': gettext('You have a medication reminder.'), 'preview_body': DETAILS},
                        source_module='reminders', source_type='dose', source_id=d.pk, link='reminders_today',
                        dedupe_key=f'dose:{d.pk}:upcoming:{int(d.scheduled_for.timestamp())}',
                        expires_at=d.scheduled_for + DUE_WINDOW, now=now)
        if prefs.unrecorded_dose_reminders:
            for d in pending.filter(scheduled_for__gte=now - datetime.timedelta(hours=24),
                                    scheduled_for__lte=now - DUE_WINDOW):
                if d.state(now) != 'not_recorded':
                    continue
                publish(category=Category.MEDICATION, kind='dose_unrecorded', profile=profile, recipients=[recipient],
                        texts=lambda r, d=d: {
                            'title': gettext('Not recorded: {medicine}, {time}{for_whom}').format(
                                medicine=d.medication.display_name, time=_when(d.scheduled_for, tz),
                                for_whom=_for(profile)),
                            'body': DOSE_SAFETY,
                            'preview_title': gettext('A medication dose was not recorded'),
                            'preview_body': gettext('Open MY HEALTH to record it.')},
                        source_module='reminders', source_type='dose', source_id=d.pk, link='reminders_history',
                        dedupe_key=f'dose:{d.pk}:unrecorded:{int(d.scheduled_for.timestamp())}',
                        expires_at=d.scheduled_for + datetime.timedelta(hours=36), now=now)
        if prefs.course_end_reminders:
            today = now.astimezone(tz).date()
            for m in Medication.objects.filter(user=profile, status=Medication.Status.ACTIVE,
                                               end_date__gte=today, end_date__lte=today + datetime.timedelta(days=2)):
                publish(category=Category.MEDICATION, kind='course_ending', profile=profile, recipients=[recipient],
                        texts=lambda r, m=m: {
                            'title': gettext('{medicine}: schedule ends on {date}{for_whom}').format(
                                medicine=m.display_name, date=ldate(m.end_date, 'j M'), for_whom=_for(profile)),
                            'body': gettext('This is the end date you entered. MY HEALTH does not extend or change '
                                            'schedules — ask your doctor if you are unsure whether to continue.'),
                            'preview_title': gettext('A medication schedule ends soon'), 'preview_body': DETAILS},
                        source_module='medicines', source_type='medication', source_id=m.pk, link='medicines',
                        dedupe_key=f'course:{m.pk}:ending:{m.end_date.isoformat()}', now=now)


LEGACY_LINKS = {'/app/medicines/inventory/': 'inventory'}
LEGACY_PREVIEW = {'dose_due': gettext_lazy('You have a medication reminder.'),
                  'low_stock': gettext_lazy('You have a medication stock reminder.'),
                  'course_completed': gettext_lazy('A medication schedule has finished.')}


def _legacy_texts(legacy, profile):
    """Stage 5 notification rebuilt in the recipient's language from its record
    (falls back to the stored text when the record is gone)."""
    med = legacy.medication
    dose = legacy.dose
    title, body = legacy.title, legacy.body
    if legacy.kind == 'dose_due' and med and dose:
        tz = user_tz(profile)
        title = gettext('Time for {display_name}').format(display_name=med.display_name)
        body = gettext('{amount} · planned for {time}').format(
            amount=f'{dose.dose_amount.normalize():f} {med.unit_label}', time=_when(dose.scheduled_for, tz, 'H:i'))
    elif legacy.kind == 'low_stock' and med:
        title = gettext('{display_name}: running low').format(display_name=med.display_name)
        body = gettext('{amount} {unit} left. Consider asking your pharmacy or doctor in time.').format(
            amount=f'{(med.stock_quantity or 0).normalize():f}', unit=med.unit_label)
    elif legacy.kind == 'course_completed' and med:
        title = gettext('{display_name}: course finished').format(display_name=med.display_name)
        body = gettext('The end date you set ({end_date}) has passed.').format(end_date=ldate(med.end_date))
    return {'title': title + _for(profile), 'body': body,
            'preview_title': LEGACY_PREVIEW.get(legacy.kind, gettext_lazy('You have a MY HEALTH notification.')),
            'preview_body': DETAILS}


def mirror_legacy(legacy):
    """A Stage 5 ``reminders.Notification`` (dose time, low stock, course
    completed) becomes a center notification for every recipient."""
    profile = legacy.user
    publish(category=Category.MEDICATION, kind=legacy.kind, profile=profile,
            texts=lambda r: _legacy_texts(legacy, profile), source_module='reminders',
            source_type='dose' if legacy.dose_id else 'medication',
            source_id=legacy.dose_id or legacy.medication_id,
            link=LEGACY_LINKS.get(legacy.url, 'reminders_today'), dedupe_key=f'legacy:{legacy.pk}',
            legacy_id=legacy.pk, scheduled_for=legacy.created_at or timezone.now())


def cancel_obsolete(now=None):
    """Dose notifications that no longer apply: the dose was recorded, deleted
    (schedule changed) or moved. Appointment reminders that no longer apply."""
    from apps.doctors.models import Appointment
    from apps.reminders.models import DoseEvent
    now = now or timezone.now()
    count = 0
    open_items = Notification.objects.filter(source_type='dose', cancelled_at__isnull=True, read_at__isnull=True)
    doses = {d.pk: d for d in DoseEvent.objects.filter(pk__in=set(open_items.values_list('source_id', flat=True)))}
    stale = []
    for item in open_items.only('pk', 'source_id', 'dedupe_key', 'kind'):
        dose = doses.get(item.source_id)
        if dose is None or dose.status != DoseEvent.Status.PENDING:
            stale.append(item.pk)
        elif item.kind in ('dose_upcoming', 'dose_unrecorded') and not item.dedupe_key.endswith(
                f':{int(dose.scheduled_for.timestamp())}'):
            stale.append(item.pk)
    count += cancel(Notification.objects.filter(pk__in=stale), now=now)
    appt_items = Notification.objects.filter(source_type='appointment', kind='appointment_reminder',
                                             cancelled_at__isnull=True)
    appts = {a.pk: a for a in Appointment.objects.filter(pk__in=set(appt_items.values_list('source_id', flat=True)))}
    stale = [i.pk for i in appt_items.only('pk', 'source_id', 'dedupe_key')
             if (a := appts.get(i.source_id)) is None or a.status != 'confirmed'
             or not i.dedupe_key.endswith(f':{int(a.starts_at.timestamp())}')]
    count += cancel(Notification.objects.filter(pk__in=stale), now=now)
    return count


# ================================================================== appointments

def _demo(appointment):
    return appointment.is_simulated or appointment.doctor.is_demo


def appointment_reminders(now=None):
    from apps.doctors.models import Appointment
    now = now or timezone.now()
    upcoming = (Appointment.objects.filter(status='confirmed', starts_at__gt=now,
                                           starts_at__lte=now + datetime.timedelta(days=7))
                .select_related('doctor__source', 'patient'))
    for a in upcoming:
        for recipient in recipients_for(a.patient):
            prefs = get_settings(recipient)
            if not prefs.appointment_lead_hours or a.starts_at > now + datetime.timedelta(hours=prefs.appointment_lead_hours):
                continue
            tz = user_tz(recipient, prefs)
            demo = _demo(a)

            def texts(r, a=a, tz=tz, demo=demo):
                when = _when(a.starts_at, tz)
                if demo:
                    title = gettext('DEMO (simulated): appointment with {doctor} on {time}').format(
                        doctor=a.doctor.full_name, time=when)
                    body = gettext('Simulated DEMO appointment — no real appointment exists.')
                    preview = gettext('Upcoming appointment (DEMO, simulated)')
                else:
                    title = gettext('Appointment with {doctor} on {time}').format(doctor=a.doctor.full_name, time=when)
                    body = gettext('Confirmed by the provider. Times are shown in your time zone.')
                    preview = gettext('Upcoming appointment')
                return {'title': title + _for(a.patient), 'body': body, 'preview_title': preview,
                        'preview_body': DETAILS}
            publish(category=Category.APPOINTMENT, kind='appointment_reminder', profile=a.patient, recipients=[recipient],
                    texts=texts, source_module='doctors', source_type='appointment',
                    source_id=a.pk, link='appointment', link_args=[a.pk], is_demo=demo,
                    dedupe_key=f'appt:{a.pk}:reminder:{int(a.starts_at.timestamp())}', expires_at=a.starts_at, now=now)


APPOINTMENT_TEXT = {
    'requested': (gettext_lazy('Appointment request sent'),
                  gettext_lazy('This is a request, NOT a confirmed appointment. You will be notified when the provider '
                               'answers.')),
    'confirmed': (gettext_lazy('Appointment confirmed'), gettext_lazy('The provider confirmed this appointment.')),
    'rejected': (gettext_lazy('Appointment request declined'), gettext_lazy('The provider declined the request.')),
    'cancelled': (gettext_lazy('Appointment cancelled'), gettext_lazy('This appointment was cancelled.')),
}
DEMO_APPOINTMENT_TITLE = {
    'requested': gettext_lazy('DEMO (simulated): appointment request sent'),
    'confirmed': gettext_lazy('DEMO (simulated): appointment confirmed'),
    'rejected': gettext_lazy('DEMO (simulated): appointment request declined'),
    'cancelled': gettext_lazy('DEMO (simulated): appointment cancelled'),
}


def appointment_event(event):
    a = event.appointment
    if event.to_status not in APPOINTMENT_TEXT:
        return
    demo = _demo(a)

    def texts(r):
        title, body = APPOINTMENT_TEXT[event.to_status]
        if demo:
            title = DEMO_APPOINTMENT_TITLE[event.to_status]
            body = gettext('Simulated with a fictional DEMO provider — no real medical appointment was booked.')
        when = _when(a.starts_at, user_tz(r))
        return {'title': f'{title}: {a.doctor.full_name}, {when}{_for(a.patient)}', 'body': body,
                'preview_title': (gettext('Appointment update (DEMO, simulated)') if demo
                                  else gettext('Appointment update')),
                'preview_body': DETAILS}

    for recipient in recipients_for(a.patient):
        publish(category=Category.APPOINTMENT, kind=f'appointment_{event.to_status}', profile=a.patient,
                recipients=[recipient], texts=texts, source_module='doctors', source_type='appointment',
                source_id=a.pk, link='appointment', link_args=[a.pk], is_demo=demo,
                priority=Priority.NORMAL, dedupe_key=f'appt:{a.pk}:event:{event.pk}')
    provider = a.doctor.user
    if provider is not None and event.actor_role != 'provider' and event.to_status in ('requested', 'cancelled'):
        publish(category=Category.APPOINTMENT, kind=f'provider_{event.to_status}', recipients=[provider],
                texts=lambda r: {
                    'title': (gettext('New appointment request: {time}') if event.to_status == 'requested'
                              else gettext('Appointment cancelled by the patient: {time}')).format(
                        time=_when(a.starts_at, user_tz(r))),
                    'body': gettext('Open the provider dashboard to answer.'),
                    'preview_title': gettext('Provider: appointment update')},
                source_module='doctors', source_type='appointment', source_id=a.pk, link='provider_home',
                dedupe_key=f'appt:{a.pk}:provider:{event.pk}')


def doctor_message(message):
    c = message.conversation
    if c.doctor.user_id is None:
        return
    if message.sender_role == 'provider':
        publish(category=Category.MESSAGE, kind='message_from_doctor', profile=c.patient,
                texts=lambda r: {
                    'title': gettext('New message from {doctor}{for_whom}').format(doctor=c.doctor.full_name,
                                                                                  for_whom=_for(c.patient)),
                    'body': gettext('Messages are not an emergency service.'),
                    'preview_title': gettext('You have a new message in MY HEALTH')},
                source_module='doctors', source_type='conversation', source_id=c.pk, link='patient_conversation',
                link_args=[c.pk], dedupe_key=f'msg:{message.pk}')
    else:
        publish(category=Category.MESSAGE, kind='message_from_patient', recipients=[c.doctor.user],
                texts=lambda r: {'title': gettext('New message from a patient'),
                                 'body': gettext('Open your provider messages to read it.'),
                                 'preview_title': gettext('You have a new message in MY HEALTH')},
                source_module='doctors', source_type='conversation', source_id=c.pk, link='provider_conversation',
                link_args=[c.pk], dedupe_key=f'msg:{message.pk}')


# ================================================================== prescriptions & lab reports

READ_OK = ('ok',)
READ_FAILED = ('nothing_found', 'no_text', 'failed', 'unavailable')


def prescription(rx):
    if rx.status == 'confirmed':
        cancel(Notification.objects.filter(source_type='prescription', source_id=rx.pk, read_at__isnull=True))
        return
    status = rx.recognition_status
    if status not in READ_OK + READ_FAILED:
        return
    ok = status in READ_OK
    publish(category=Category.PRESCRIPTION, kind='prescription_review' if ok else 'prescription_failed', profile=rx.user,
            texts=lambda r: {
                'title': (gettext('Prescription read — please check and confirm it') if ok
                          else gettext('The prescription could not be read automatically')) + _for(rx.user),
                'body': (gettext('Nothing is used until you compare it with the document and confirm it.') if ok
                         else gettext('The document is saved. Enter the medicines while looking at it.')),
                'preview_title': gettext('A prescription needs your review')},
            source_module='prescriptions', source_type='prescription', source_id=rx.pk, link='prescription_review',
            link_args=[rx.pk], dedupe_key=f'rx:{rx.pk}:{status}')


def lab_report(report):
    if report.status == 'confirmed':
        cancel(Notification.objects.filter(source_type='lab_report', source_id=report.pk, read_at__isnull=True))
        return
    status = report.recognition_status
    if status not in READ_OK + READ_FAILED:
        return
    ok = status in READ_OK
    publish(category=Category.LAB, kind='lab_review' if ok else 'lab_failed', profile=report.user,
            texts=lambda r: {
                'title': (gettext('Lab report read — results need your confirmation') if ok
                          else gettext('The lab report could not be read automatically')) + _for(report.user),
                'body': (gettext('Results are not used anywhere until you check each row against the document and '
                                 'confirm.') if ok
                         else gettext('The document is saved. You can enter the results yourself.')),
                'preview_title': gettext('A lab report needs your review')},
            source_module='reports', source_type='lab_report', source_id=report.pk, link='lab_review',
            link_args=[report.pk], dedupe_key=f'lab:{report.pk}:{status}')


# ================================================================== family, assistant, security, system

def family_access_granted(access):
    if access.role == 'owner':
        return
    publish(category=Category.FAMILY, kind='family_access_granted', recipients=[access.grantee],
            texts=lambda r: {
                'title': gettext('You can now open the medical profile of {name} ({role})').format(
                    name=access.member.full_name, role=access.get_role_display()),
                'body': gettext('Notifications about this profile are off unless you turn on family notifications.'),
                'preview_title': gettext('Your Family Health access changed')},
            source_module='family', link='family',
            dedupe_key=f'family:{access.pk}:granted:{int(access.granted_at.timestamp())}')


def family_access_ended(access, now=None):
    now = now or timezone.now()
    publish(category=Category.FAMILY, kind='family_access_ended', recipients=[access.grantee],
            texts=lambda r: {
                'title': gettext('Your access to the medical profile of {name} has ended').format(
                    name=access.member.full_name),
                'body': gettext('Notifications about that profile were removed from your account.'),
                'preview_title': gettext('Your Family Health access changed')},
            source_module='family', link='family',
            dedupe_key=f'family:{access.pk}:ended:{int(now.timestamp())}', now=now)


def family_invitation(invitation):
    from django.contrib.auth import get_user_model
    account = get_user_model().objects.filter(email__iexact=invitation.recipient_email, is_active=True,
                                              is_family_profile=False).first()
    if account is None or account.pk == invitation.inviter_id:
        return
    publish(category=Category.FAMILY, kind='family_invitation', recipients=[account],
            texts=lambda r: {
                'title': gettext('You have a new Family Health invitation'),
                'body': gettext('Use the link you received from the person who invited you, or open your invitations.'),
                'preview_title': gettext('You have a new Family Health invitation')},
            source_module='family', link='family_invitations', dedupe_key=f'invite:{invitation.pk}')


def assistant_conversations_removed(grantee, count):
    if count:
        from django.utils.translation import ngettext
        publish(category=Category.ASSISTANT, kind='assistant_purged', recipients=[grantee],
                texts=lambda r: {
                    'title': ngettext('%(count)d AI Assistant conversation about a family profile was deleted',
                                      '%(count)d AI Assistant conversations about a family profile were deleted',
                                      count) % {'count': count},
                    'body': gettext("Your access to that profile ended, so conversations containing that person's "
                                    'information were removed.'),
                    'preview_title': gettext('AI Assistant conversations were removed')},
                source_module='ai_assistant', link='assistant',
                dedupe_key=f'assistant:purge:{int(timezone.now().timestamp() * 1000)}')


SECURITY_TEXT = {
    'password_change': (gettext_lazy('Your password was changed'),
                        gettext_lazy('If this was not you, reset your password now.')),
    'password_reset_complete': (gettext_lazy('Your password was reset'),
                                gettext_lazy('If this was not you, contact support and reset it again.')),
    'login_failed': (gettext_lazy('Failed sign-in attempt to your account'),
                     gettext_lazy('If this was not you, consider changing your password.')),
}


def security(log):
    text = SECURITY_TEXT.get(log.action)
    if text is None or log.user_id is None or log.user.is_family_profile:
        return
    stamp = log.created_at or timezone.now()
    key = (f'security:{log.action}:{stamp:%Y%m%d%H}' if log.action == 'login_failed'
           else f'security:{log.action}:{log.pk}')
    publish(category=Category.SECURITY, kind=log.action, recipients=[log.user],
            texts=lambda r: {'title': text[0], 'body': text[1], 'preview_title': text[0], 'preview_body': text[1]},
            source_module='accounts', link='account_settings', priority=Priority.HIGH, dedupe_key=key)


def announcement_recipients(item):
    """Audience by NON-SENSITIVE criteria only (never diagnoses or medical records)."""
    from django.contrib.auth import get_user_model
    from django.db.models import Exists, OuterRef

    from apps.doctors.models import Doctor
    users = get_user_model().objects.filter(is_active=True, is_family_profile=False)
    provider = Exists(Doctor.objects.filter(user=OuterRef('pk'), is_active=True))
    if item.audience == 'providers':
        users = users.filter(provider)
    elif item.audience == 'patients':
        users = users.exclude(provider)
    elif item.audience == 'country':
        users = users.filter(country_id=item.audience_country_id) if item.audience_country_id else users.none()
    elif item.audience == 'language':
        users = users.filter(language=item.audience_language) if item.audience_language else users.none()
    return users


def announcement(item, now=None):
    """Staff announcements are published as written (not machine-translated): each recipient
    gets the version in their language when the author wrote one, otherwise English."""
    from apps.core.i18n import language_for
    now = now or timezone.now()
    users = list(announcement_recipients(item))

    def texts(r):
        title, message = item.text_for(language_for(r))
        return {'title': title, 'body': message, 'preview_title': title, 'preview_body': message[:200]}

    created = publish(category=Category.SYSTEM, kind='announcement', recipients=users, texts=texts,
                      source_module='notifications', source_type='announcement', source_id=item.pk,
                      dedupe_key=f'announce:{item.pk}', expires_at=item.expires_at, now=now)
    item.published_at = item.published_at or now
    item.save(update_fields=['published_at'])
    return len(created)


def due_announcements(now=None):
    """Publish confirmed, scheduled announcements whose time has come (called by the scheduler)."""
    from .models import Announcement
    now = now or timezone.now()
    count = 0
    for item in Announcement.objects.filter(approved_at__isnull=False, published_at__isnull=True,
                                            publish_at__lte=now):
        if item.expires_at and item.expires_at <= now:
            continue
        count += announcement(item, now=now)
    return count


# ================================================================== sleep (Stage 17.1, optional reminders)

SLEEP_WINDOW = datetime.timedelta(minutes=60)       # a reminder is created only while it is still useful
SLEEP_PREVIEW = gettext_lazy('Sleep reminder')


def _sleep_recipients(profile, moment):
    """Recipients with access whose quiet hours do not cover ``moment``."""
    from .services import in_quiet_hours
    out = []
    for r in recipients_for(profile):
        prefs = get_settings(r)
        if not in_quiet_hours(prefs, moment, user_tz(r, prefs)):
            out.append(r)
    return out


def sleep(profile, plan, now=None):
    """Bedtime / wake-up / record / weekly-summary reminders computed from the profile's own
    settings. Idempotent: one notification per type, profile, recipient and wake-up date (weekly: ISO
    week). A changed schedule applies to reminders not created yet. Nothing is sent externally unless
    the recipient enabled it (e-mail is mocked; push is a placeholder)."""
    from backend_2.son import rekomendacii as rek
    now = now or timezone.now()
    tz = user_tz(profile)
    local_now = now.astimezone(tz)
    rec = rek.rekomendaciya_dlya_vozrasta(rek.rasschitat_vozrast(profile, now))
    events = []
    if plan.wake_time is not None:
        target = rek.cel_v_minutah(plan, rec) if rec and rec.schedule_supported else None
        for offset in (0, 1):
            day = local_now.date() + datetime.timedelta(days=offset)
            wake = rek._vremya_v_poyase(day, plan.wake_time, tz)
            utc_wake = wake.astimezone(datetime.timezone.utc)
            if target:
                bed = utc_wake - datetime.timedelta(minutes=target + (plan.fall_asleep_minutes or 0))
                if plan.remind_prepare:
                    events.append(('prepare', day, bed - datetime.timedelta(minutes=plan.prepare_lead_minutes), bed))
                if plan.remind_bedtime:
                    events.append(('bedtime', day, bed, bed))
            if plan.remind_wake and rec and rec.schedule_supported:
                events.append(('wake', day, utc_wake, utc_wake))
            if plan.remind_record:
                events.append(('record', day, utc_wake + datetime.timedelta(minutes=15), utc_wake))
    texts = {
        'prepare': lambda r, at: {'title': gettext('Time to get ready for bed') + _for(profile),
                                  'body': gettext('Planned bedtime: {time}. A calm routine without screens can help.').format(
                                      time=_when(at, user_tz(r), 'H:i'))},
        'bedtime': lambda r, at: {'title': gettext('Planned bedtime') + _for(profile),
                                  'body': gettext('Your planned bedtime is {time}.').format(time=_when(at, user_tz(r), 'H:i'))},
        'wake': lambda r, at: {'title': gettext('Planned wake-up time') + _for(profile),
                               'body': gettext('Good morning. Your planned wake-up time is {time}.').format(
                                   time=_when(at, user_tz(r), 'H:i'))},
        'record': lambda r, at: {'title': gettext('Record your sleep') + _for(profile),
                                 'body': gettext('Add last night\'s sleep to your diary while you still remember it.')},
    }
    for kind, day, moment, shown in events:
        if not (moment <= now < moment + SLEEP_WINDOW):
            continue
        recipients = _sleep_recipients(profile, moment)
        if not recipients:
            continue
        publish(category=Category.SLEEP, kind=f'sleep_{kind}', dedupe_key=f'sleep:{kind}:{profile.pk}:{day.isoformat()}',
                source_module='sleep', profile=profile, recipients=recipients, link='sleep_record' if kind == 'record' else 'sleep',
                texts=lambda r, k=kind, s=shown: {**texts[k](r, s), 'preview_title': str(SLEEP_PREVIEW),
                                                  'preview_body': str(DETAILS)},
                scheduled_for=moment, expires_at=moment + datetime.timedelta(hours=12), now=now)
    if plan.remind_weekly and local_now.weekday() == 6:
        at = rek._vremya_v_poyase(local_now.date(), datetime.time(10, 0), tz)
        if at.astimezone(datetime.timezone.utc) <= now < at.astimezone(datetime.timezone.utc) + datetime.timedelta(hours=10):
            from backend_2.son import servisy
            stats = servisy.statistika(profile, local_now.date() - datetime.timedelta(days=6), local_now.date(), now)
            year, week, _ = local_now.isocalendar()
            recipients = _sleep_recipients(profile, now)
            if recipients:
                publish(category=Category.SLEEP, kind='sleep_weekly', dedupe_key=f'sleep:weekly:{profile.pk}:{year}-{week}',
                        source_module='sleep', profile=profile, recipients=recipients, link='sleep',
                        texts=lambda r: {'title': gettext('Your weekly sleep summary') + _for(profile),
                                         'body': gettext('Last 7 days: {n} days recorded, average recorded sleep {avg}.').format(
                                             n=stats['recorded_days'], avg=servisy.podpis_dlitelnosti(stats['avg_minutes'])),
                                         'preview_title': str(SLEEP_PREVIEW), 'preview_body': str(DETAILS)},
                        scheduled_for=now, now=now)
