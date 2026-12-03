"""Administration dashboard (/management/). Every view re-checks a capability on every request.
Nothing here reads patients' medical records."""

import csv
import functools
import io
import urllib.parse

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import rbac, services, stats
from .models import DirectoryReport, SupportTicket

User = get_user_model()
PAGE = 25

NAV = [  # (url name, label, icon, capability)
    ('management:dashboard', gettext_lazy('Overview'), 'grid', 'view_dashboard'),
    ('management:users', gettext_lazy('Users'), 'user', 'view_users'),
    ('management:roles', gettext_lazy('Roles & permissions'), 'lock', 'view_users'),
    ('management:applications', gettext_lazy('Provider verification'), 'shield', 'manage_providers'),
    ('management:doctors', gettext_lazy('Doctors'), 'heart', 'manage_providers'),
    ('management:clinics', gettext_lazy('Clinics'), 'pin', 'manage_providers'),
    ('management:moderation', gettext_lazy('Moderation'), 'chat', 'moderate_content'),
    ('management:pharmacies', gettext_lazy('Pharmacies'), 'box', 'manage_directory'),
    ('management:catalog', gettext_lazy('Medical catalog'), 'pill', 'manage_catalog'),
    ('management:geography', gettext_lazy('Countries & cities'), 'globe', 'manage_geography'),
    ('management:tickets', gettext_lazy('Support tickets'), 'mail', 'handle_tickets'),
    ('management:announcements', gettext_lazy('Announcements'), 'bell', 'manage_announcements'),
    ('management:notifications', gettext_lazy('Notifications'), 'clock', 'view_notifications_ops'),
    ('management:ai', gettext_lazy('AI operations'), 'gauge', 'view_ai_ops'),
    ('management:analytics', gettext_lazy('Platform analytics'), 'pulse', 'view_analytics'),
    ('management:audit', gettext_lazy('Security audit'), 'history', 'view_audit'),
    ('management:system', gettext_lazy('System'), 'gear', 'view_config'),
    ('management:translations', gettext_lazy('Translations'), 'note', 'view_translations'),
]


def admin_view(cap):
    """Deny by default: signed in, active, not a family profile, and holding ``cap``."""
    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not rbac.has_cap(request.user, cap):
                log_action(AuditLog.Action.ADMIN_DENIED, request=request, user=request.user, capability=cap,
                           path=request.path[:120])
                return render(request, 'platform_admin/denied.html', {'nav': []}, status=403)
            return view(request, *args, **kwargs)
        wrapper.capability = cap
        return wrapper
    return decorator


def ctx(request, active, **extra):
    caps = rbac.caps(request.user)
    nav = [{'url': reverse(n), 'label': label, 'icon': icon, 'active': n == active}
           for n, label, icon, cap in NAV if cap in caps]
    open_tickets = SupportTicket.objects.exclude(status__in=['resolved', 'closed']).count() \
        if 'handle_tickets' in caps else 0
    pending_apps = 0
    if 'manage_providers' in caps:
        from apps.doctors.models import ProviderApplication
        pending_apps = ProviderApplication.objects.filter(status__in=['pending', 'under_review']).count()
    return {'nav': nav, 'caps': caps, 'my_roles': [rbac.ROLES[r][0] for r in rbac.roles_of(request.user)],
            'indicators': {'tickets': open_tickets, 'applications': pending_apps}, **extra}


def paginate(request, qs, per=PAGE):
    page = Paginator(qs, per).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return page, params.urlencode()


def _post_action(req, fn, success, *args, **kwargs):
    """Run a service call; show its error instead of a crash. Returns True on success."""
    request = req
    try:
        result = fn(*args, **kwargs)
    except PermissionDenied as exc:
        messages.error(request, str(exc) or gettext('You do not have permission for this administrative action.'))
        return False
    except ValidationError as exc:
        text = '; '.join(m for msgs in getattr(exc, 'message_dict', {'': exc.messages}).values() for m in msgs)
        messages.error(request, text)
        return False
    except services.AdminError as exc:
        messages.error(request, str(exc))
        return False
    except Exception as exc:                          # service errors of other apps (e.g. DoctorsError)
        if exc.__class__.__name__ in ('DoctorsError', 'Forbidden', 'Conflict'):
            messages.error(request, str(exc))
            return False
        raise
    messages.success(request, success if not callable(success) else success(result))
    return True


def _back(request, fallback):
    target = request.POST.get('next') or ''
    from django.utils.http import url_has_allowed_host_and_scheme
    if target.startswith('/management/') and url_has_allowed_host_and_scheme(target, {request.get_host()}):
        return redirect(target)
    return redirect(fallback)


# ---------------------------------------------------------------- overview & search
@admin_view('view_dashboard')
def dashboard(request):
    if not request.session.get('admin_access_logged'):
        log_action(AuditLog.Action.ADMIN_ACCESS, request=request, user=request.user)
        request.session['admin_access_logged'] = True
    data = stats.overview()
    months = stats.registrations_by_month(12)
    peak = max([n for _, n in months] + [1])
    return render(request, 'platform_admin/dashboard.html', ctx(
        request, 'management:dashboard', data=data, definitions=stats.DEFINITIONS,
        months=[(m, n, round(n * 100 / peak)) for m, n in months]))


@admin_view('view_dashboard')
def search(request):
    q = (request.GET.get('q') or '').strip()[:80]
    caps = rbac.caps(request.user)
    groups = []
    if len(q) >= 2:
        if 'view_users' in caps:
            users = services.admin_accounts().filter(Q(email__icontains=q) | Q(first_name__icontains=q)
                                                     | Q(last_name__icontains=q))[:10]
            groups.append((gettext('Users'), [(u.email, u.display_name, reverse('management:user', args=[u.pk]))
                                              for u in users]))
        if 'manage_providers' in caps:
            from apps.doctors.models import Clinic, Doctor
            groups.append((gettext('Doctors'), [(d.full_name, d.source.name, reverse('management:doctor', args=[d.pk]))
                                                for d in Doctor.objects.select_related('source')
                                                .filter(full_name__icontains=q)[:10]]))
            groups.append((gettext('Clinics'), [(c.name, c.city.label, reverse('management:clinic', args=[c.pk]))
                                                for c in Clinic.objects.select_related('city')
                                                .filter(name__icontains=q)[:10]]))
        if 'manage_directory' in caps:
            from apps.pharmacies.models import Pharmacy
            groups.append((gettext('Pharmacies'), [(p.name, p.city.label, reverse('management:pharmacies') +
                                                    '?q=' + urllib.parse.quote(p.name))
                                                   for p in Pharmacy.objects.select_related('city')
                                                   .filter(name__icontains=q)[:10]]))
        if 'handle_tickets' in caps:
            tickets = SupportTicket.objects.filter(Q(reference__iexact=q) | Q(subject__icontains=q))[:10]
            groups.append((gettext('Support tickets'), [(t.reference, t.subject,
                                                         reverse('management:ticket', args=[t.reference]))
                                                        for t in tickets]))
    return render(request, 'platform_admin/search.html', ctx(request, '', q=q, groups=groups))


# ---------------------------------------------------------------- users & roles
@admin_view('view_users')
def users(request):
    from apps.accounts.models import City, Country
    qs = services.admin_accounts().select_related('country', 'city__country').order_by('-date_joined')
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    status = request.GET.get('status')
    if status == 'active':
        qs = qs.filter(is_active=True)
    elif status == 'suspended':
        qs = qs.filter(is_active=False)
    if request.GET.get('country', '').isdigit():
        qs = qs.filter(country_id=int(request.GET['country']))
    if request.GET.get('city', '').isdigit():
        qs = qs.filter(city_id=int(request.GET['city']))
    role = request.GET.get('role')
    if role == rbac.SUPER_ADMIN:
        qs = qs.filter(is_superuser=True)
    elif role in rbac.ROLES:
        qs = qs.filter(groups__name=rbac.group_name(role))
    for key, lookup in (('joined_from', 'date_joined__date__gte'), ('joined_to', 'date_joined__date__lte')):
        d = parse_date(request.GET.get(key) or '')
        if d:
            qs = qs.filter(**{lookup: d})
    page, query = paginate(request, qs.prefetch_related('groups'))
    for u in page:
        u.role_labels = [rbac.ROLES[r][0] for r in rbac.roles_of(u)]
    return render(request, 'platform_admin/users.html', ctx(
        request, 'management:users', page=page, query=query, q=q,
        countries=Country.objects.all(), cities=City.objects.select_related('country'),
        roles=[(k, v[0]) for k, v in rbac.ROLES.items()]))


@admin_view('view_users')
def user_detail(request, pk):
    target = get_object_or_404(services.admin_accounts(), pk=pk)
    from apps.doctors.services import provider_doctor
    events = AuditLog.objects.filter(Q(user=target) & Q(action__in=SECURITY_ACTIONS)).order_by('-created_at')[:15]
    admin_events = AuditLog.objects.filter(action__in=[AuditLog.Action.ACCOUNT_STATUS, AuditLog.Action.ROLE_CHANGE,
                                                       AuditLog.Action.SESSIONS_REVOKED],
                                           metadata__target=target.pk).select_related('user')[:15]
    return render(request, 'platform_admin/user_detail.html', ctx(
        request, 'management:users', target=target, target_roles=rbac.roles_of(target),
        is_provider=provider_doctor(target) is not None, events=events, admin_events=admin_events,
        assignable=[(r, rbac.ROLES[r][0]) for r in services.assignable_roles(request.user)],
        target_role_labels=[rbac.ROLES[r][0] for r in rbac.roles_of(target)]))


@require_POST
@admin_view('view_users')
def user_action(request, pk):
    target = get_object_or_404(services.admin_accounts(), pk=pk)
    action = request.POST.get('action')
    reason, password = request.POST.get('reason'), request.POST.get('password')
    if action == 'suspend':
        _post_action(request, services.suspend, gettext('Account suspended. All its sessions were ended.'),
                     request.user, target, reason, password, request=request)
    elif action == 'reactivate':
        _post_action(request, services.reactivate, gettext('Account reactivated.'), request.user, target, reason,
                     password, request=request)
    elif action == 'revoke_sessions':
        _post_action(request, services.revoke_user_sessions,
                     lambda n: gettext('%(count)s session(s) ended.') % {'count': n},
                     request.user, target, reason, request=request)
    elif action == 'roles':
        _post_action(request, services.set_roles, gettext('Roles updated.'), request.user, target,
                     request.POST.getlist('roles'), reason, password, request=request)
    else:
        messages.error(request, gettext('Unknown action.'))
    return redirect('management:user', pk=target.pk)


@admin_view('view_users')
def roles(request):
    matrix = [(cap, [cap in caps for _, (_, caps) in rbac.ROLES.items()]) for cap in rbac.ALL]
    from .models import CAPABILITIES
    labels = dict(CAPABILITIES)
    counts = {r: (User.objects.filter(is_superuser=True, is_active=True).count() if r == rbac.SUPER_ADMIN else
                  User.objects.filter(groups__name=rbac.group_name(r)).count()) for r in rbac.ROLES}
    return render(request, 'platform_admin/roles.html', ctx(
        request, 'management:roles', roles=[(k, v[0], counts[k]) for k, v in rbac.ROLES.items()],
        matrix=[(cap, labels[cap], row) for cap, row in matrix]))


# ---------------------------------------------------------------- providers
@admin_view('manage_providers')
def applications(request):
    from apps.doctors.models import ProviderApplication
    qs = ProviderApplication.objects.select_related('user', 'specialty', 'reviewed_by')
    status = request.GET.get('status', 'open')
    if status == 'open':
        qs = qs.filter(status__in=['pending', 'under_review'])
    elif status in ProviderApplication.Status.values:
        qs = qs.filter(status=status)
    page, query = paginate(request, qs)
    return render(request, 'platform_admin/applications.html', ctx(
        request, 'management:applications', page=page, query=query, status=status,
        statuses=ProviderApplication.Status.choices))


@admin_view('manage_providers')
def application(request, pk):
    from apps.doctors.models import ProviderApplication
    item = get_object_or_404(ProviderApplication.objects.select_related('user', 'doctor', 'specialty', 'reviewed_by'),
                             pk=pk)
    if request.method == 'POST':
        _post_action(request, services.decide_application, gettext('Decision recorded.'), request.user, item,
                     request.POST.get('decision'), request.POST.get('reason'), request=request)
        return redirect('management:application', pk=pk)
    return render(request, 'platform_admin/application.html', ctx(request, 'management:applications', item=item))


@admin_view('manage_providers')
def doctors(request):
    from apps.doctors.models import Doctor
    qs = Doctor.objects.select_related('source').prefetch_related('specialties', 'clinics__city').order_by('full_name')
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(full_name__icontains=q)
    qs = _filter_directory(request, qs)
    page, query = paginate(request, qs)
    return render(request, 'platform_admin/doctors.html', ctx(request, 'management:doctors', page=page, query=query,
                                                              q=q, kind='doctor'))


@admin_view('manage_providers')
def clinics(request):
    from apps.doctors.models import Clinic
    qs = Clinic.objects.select_related('source', 'city__country').order_by('name')
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(name__icontains=q)
    qs = _filter_directory(request, qs)
    page, query = paginate(request, qs)
    return render(request, 'platform_admin/doctors.html', ctx(request, 'management:clinics', page=page, query=query,
                                                              q=q, kind='clinic'))


def _filter_directory(request, qs):
    source = request.GET.get('source')
    if source == 'demo':
        qs = qs.filter(source__kind='demo')
    elif source == 'real':
        qs = qs.exclude(source__kind='demo')
    if request.GET.get('verified') in ('verified', 'unverified'):
        qs = qs.filter(verification_status=request.GET['verified'])
    if request.GET.get('visible') in ('1', '0'):
        qs = qs.filter(is_active=request.GET['visible'] == '1')
    return qs


def _provider_detail(request, model, pk, active):
    from apps.doctors.models import VerificationRecord
    obj = get_object_or_404(model.objects.select_related('source'), pk=pk)
    is_doctor = model.__name__ == 'Doctor'
    if request.method == 'POST':
        action, reason = request.POST.get('action'), request.POST.get('reason')
        if action in ('show', 'hide'):
            _post_action(request, services.set_visibility, gettext('Visibility changed.'), request.user, obj,
                         action == 'show', reason, 'manage_providers', request=request)
        elif action in ('verify', 'revoke'):
            _post_action(request, services.set_verification, gettext('Verification updated.'), request.user, obj,
                         action == 'verify', request.POST.get('method'), request.POST.get('reference'), reason,
                         request=request)
        return redirect(request.path)
    records = VerificationRecord.objects.filter(**{'doctor' if is_doctor else 'clinic': obj}).select_related(
        'verified_by')
    reports = DirectoryReport.objects.filter(target_type='doctor' if is_doctor else 'clinic', target_id=obj.pk)[:20]
    reviews = obj.reviews.values('status').annotate(n=Count('id')) if hasattr(obj, 'reviews') else []
    return render(request, 'platform_admin/provider_detail.html', ctx(
        request, active, obj=obj, is_doctor=is_doctor, records=records, reports=reports, reviews=reviews,
        methods=VerificationRecord.Method.choices))


@admin_view('manage_providers')
def doctor(request, pk):
    from apps.doctors.models import Doctor
    return _provider_detail(request, Doctor, pk, 'management:doctors')


@admin_view('manage_providers')
def clinic(request, pk):
    from apps.doctors.models import Clinic
    return _provider_detail(request, Clinic, pk, 'management:clinics')


# ---------------------------------------------------------------- moderation
@admin_view('moderate_content')
def moderation(request):
    from apps.doctors.models import Review
    if request.method == 'POST':
        kind = request.POST.get('kind')
        if kind == 'review':
            review = get_object_or_404(Review, pk=request.POST.get('id'))
            _post_action(request, services.moderate_review, gettext('Moderation decision recorded.'), request.user,
                         review, request.POST.get('decision'), request.POST.get('reason'), request=request)
        elif kind == 'report':
            report = get_object_or_404(DirectoryReport, pk=request.POST.get('id'))
            _post_action(request, services.handle_report, gettext('Report handled.'), request.user, report,
                         request.POST.get('decision'), request.POST.get('reason'), request=request)
        return redirect(request.get_full_path())
    status = request.GET.get('status', 'hidden')
    reviews = Review.objects.select_related('doctor', 'clinic').annotate(n_reports=Count('reports'))
    if status in Review.Status.values:
        reviews = reviews.filter(status=status)
    page, query = paginate(request, reviews.order_by('-created_at'))
    reports = DirectoryReport.objects.filter(status='open')
    if not rbac.has_cap(request.user, 'manage_directory'):
        reports = reports.exclude(target_type='pharmacy')
    if not rbac.has_cap(request.user, 'manage_providers'):
        reports = reports.filter(target_type='pharmacy')
    return render(request, 'platform_admin/moderation.html', ctx(
        request, 'management:moderation', page=page, query=query, status=status, statuses=Review.Status.choices,
        reports=reports[:50]))


# ---------------------------------------------------------------- pharmacies & catalog
@admin_view('manage_directory')
def pharmacies(request):
    from apps.pharmacies.models import DataSource, Pharmacy
    if request.method == 'POST':
        item = get_object_or_404(Pharmacy, pk=request.POST.get('id'))
        _post_action(request, services.set_visibility, gettext('Visibility changed.'), request.user, item,
                     request.POST.get('action') == 'show', request.POST.get('reason'), 'manage_directory',
                     request=request)
        return redirect(request.get_full_path())
    qs = Pharmacy.objects.select_related('source', 'city').annotate(offers_n=Count('offers')).order_by('name')
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(name__icontains=q)
    if request.GET.get('kind') in DataSource.Kind.values:
        qs = qs.filter(source__kind=request.GET['kind'])
    if request.GET.get('visible') in ('1', '0'):
        qs = qs.filter(is_active=request.GET['visible'] == '1')
    page, query = paginate(request, qs)
    sources = DataSource.objects.annotate(pharmacies_n=Count('pharmacies', distinct=True)).order_by('name')
    reports = DirectoryReport.objects.filter(target_type='pharmacy', status='open').count()
    return render(request, 'platform_admin/pharmacies.html', ctx(
        request, 'management:pharmacies', page=page, query=query, q=q, sources=sources, kinds=DataSource.Kind.choices,
        open_reports=reports))


@admin_view('manage_catalog')
def catalog(request):
    from apps.alternatives.models import ActiveIngredient, MedicineProduct
    from apps.doctors.models import Specialty
    if request.method == 'POST':
        if request.POST.get('kind') == 'specialty':
            item = get_object_or_404(Specialty, pk=request.POST.get('id'))
            _post_action(request, services.set_visibility, gettext('Visibility changed.'), request.user, item,
                         request.POST.get('action') == 'show', request.POST.get('reason'), 'manage_catalog',
                         request=request)
        else:
            item = get_object_or_404(MedicineProduct, pk=request.POST.get('id'))
            _post_action(request, services.set_product_status, gettext('Catalog status changed.'), request.user,
                         item, request.POST.get('status'), request.POST.get('source_reference'),
                         request.POST.get('reason'), request=request)
        return redirect(request.get_full_path())
    qs = MedicineProduct.objects.select_related('source', 'dose_form').order_by('brand_name')
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(brand_name__icontains=q)
    if request.GET.get('status') in MedicineProduct.Status.values:
        qs = qs.filter(status=request.GET['status'])
    page, query = paginate(request, qs)
    return render(request, 'platform_admin/catalog.html', ctx(
        request, 'management:catalog', page=page, query=query, q=q, statuses=MedicineProduct.Status.choices,
        ingredients=ActiveIngredient.objects.count(), specialties=Specialty.objects.order_by('sort_order', 'name')))


# ---------------------------------------------------------------- geography
@admin_view('manage_geography')
def geography(request):
    from apps.accounts.models import City, Country
    if request.method == 'POST':
        model = Country if request.POST.get('kind') == 'country' else City
        obj = get_object_or_404(model, pk=request.POST.get('id'))
        if request.POST.get('action') == 'timezone' and model is City:
            _post_action(request, services.set_city_timezone, gettext('Time zone changed.'), request.user, obj,
                         request.POST.get('timezone', ''), request.POST.get('reason'), request=request)
        else:
            _post_action(request, services.set_geo_active, gettext('Saved.'), request.user, obj,
                         request.POST.get('action') == 'activate', request.POST.get('reason'), request=request)
        return redirect(request.get_full_path())
    cities = stats.coverage_by_city()
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        cities = cities.filter(Q(name__icontains=q) | Q(country__name__icontains=q))
    countries = Country.objects.annotate(cities_n=Count('cities', distinct=True)).order_by('name')
    page, query = paginate(request, cities, 50)
    return render(request, 'platform_admin/geography.html', ctx(
        request, 'management:geography', countries=countries, page=page, query=query, q=q,
        min_group=stats.MIN_GROUP))


# ---------------------------------------------------------------- support tickets
@admin_view('handle_tickets')
def tickets(request):
    qs = SupportTicket.objects.select_related('requester', 'assigned_to')
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(Q(reference__iexact=q) | Q(subject__icontains=q) | Q(requester__email__icontains=q))
    for key in ('status', 'category', 'priority'):
        if request.GET.get(key):
            qs = qs.filter(**{key: request.GET[key]})
    if request.GET.get('mine') == '1':
        qs = qs.filter(assigned_to=request.user)
    page, query = paginate(request, qs)
    return render(request, 'platform_admin/tickets.html', ctx(
        request, 'management:tickets', page=page, query=query, q=q, statuses=SupportTicket.Status.choices,
        categories=SupportTicket.Category.choices, priorities=SupportTicket.Priority.choices))


@admin_view('handle_tickets')
def ticket(request, reference):
    item = get_object_or_404(SupportTicket.objects.select_related('requester', 'assigned_to'), reference=reference)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action in ('reply', 'note'):
            _post_action(request, services.reply, gettext('Saved.'), request.user, item, request.POST.get('body'),
                         internal=action == 'note', request=request)
        elif action == 'update':
            assignee = request.POST.get('assigned_to')
            assignee = (User.objects.filter(pk=assignee).first() if (assignee or '').isdigit() else
                        ('' if assignee == '' else None))
            _post_action(request, services.update_ticket, gettext('Ticket updated.'), request.user, item,
                         status=request.POST.get('status') or None, priority=request.POST.get('priority') or None,
                         assignee=assignee, request=request)
        return redirect('management:ticket', reference=reference)
    staff = [u for u in User.objects.filter(is_active=True, is_family_profile=False).filter(
        Q(is_superuser=True) | Q(groups__permissions__codename='handle_tickets')).distinct()
        if rbac.has_cap(u, 'handle_tickets')]
    return render(request, 'platform_admin/ticket.html', ctx(
        request, 'management:tickets', item=item, messages_list=item.messages.select_related('author'),
        statuses=SupportTicket.Status.choices, priorities=SupportTicket.Priority.choices, staff=staff,
        transitions=services.TICKET_TRANSITIONS.get(item.status, set())))


# ---------------------------------------------------------------- announcements & notifications
@admin_view('manage_announcements')
def announcements(request):
    from apps.notifications.models import Announcement
    page, query = paginate(request, Announcement.objects.order_by('-created_at'))
    return render(request, 'platform_admin/announcements.html', ctx(request, 'management:announcements', page=page,
                                                                    query=query))


@admin_view('manage_announcements')
def announcement(request, pk=None):
    from apps.accounts.models import Country
    from apps.notifications.models import Announcement
    from apps.notifications.producers import announcement_recipients
    from django.conf import settings
    item = get_object_or_404(Announcement, pk=pk) if pk else None
    if request.method == 'POST' and request.POST.get('action') == 'publish' and item:
        _post_action(request, services.publish_announcement,
                     lambda n: gettext('Scheduled.') if n is None else gettext('Published to %(count)s account(s).') % {
                         'count': n}, request.user, item, request.POST.get('password'), request=request)
        return redirect('management:announcement', pk=item.pk)
    errors = {}
    if request.method == 'POST':
        if item and (item.published_at or item.approved_at):
            messages.error(request, gettext('A published or scheduled announcement cannot be edited.'))
            return redirect('management:announcement', pk=item.pk)
        data = {f: (request.POST.get(f) or '').strip() for f in (
            'title', 'message', 'title_ru', 'message_ru', 'title_tg', 'message_tg', 'audience', 'audience_language')}
        limits = {'title': 140, 'title_ru': 140, 'title_tg': 140, 'message': 400, 'message_ru': 400, 'message_tg': 400}
        for f, n in limits.items():
            if len(data[f]) > n:
                errors[f] = gettext('Too long.')
        if not data['title'] or not data['message']:
            errors['title'] = gettext('The English title and message are required (used when no translation exists).')
        if data['audience'] not in Announcement.Audience.values:
            errors['audience'] = gettext('Choose an audience.')
        country = Country.objects.filter(pk=request.POST.get('audience_country') or 0).first()
        if data['audience'] == 'country' and not country:
            errors['audience'] = gettext('Choose a country.')
        if data['audience'] == 'language' and data['audience_language'] not in dict(settings.LANGUAGES):
            errors['audience'] = gettext('Choose a language.')
        times = {}
        for f in ('publish_at', 'expires_at'):
            raw = request.POST.get(f) or ''
            from django.utils.dateparse import parse_datetime
            value = parse_datetime(raw) if raw else None
            if raw and value is None:
                errors[f] = gettext('Use a valid date and time.')
            if value is not None and timezone.is_naive(value):
                value = timezone.make_aware(value)
            times[f] = value
        if times['publish_at'] and times['expires_at'] and times['expires_at'] <= times['publish_at']:
            errors['expires_at'] = gettext('The expiry must be after the publication time.')
        if not errors:
            values = dict(data, audience_country=country if data['audience'] == 'country' else None, **times)
            if data['audience'] != 'language':
                values['audience_language'] = ''
            if item:
                Announcement.objects.filter(pk=item.pk).update(**values)
            else:
                item = Announcement.objects.create(created_by=request.user, **values)
            log_action(AuditLog.Action.ANNOUNCEMENT, request=request, user=request.user, announcement=item.pk,
                       step='draft_saved')
            messages.success(request, gettext('Draft saved. Check the preview, then publish.'))
            return redirect('management:announcement', pk=item.pk)
    audience_count = announcement_recipients(item).count() if item else None
    return render(request, 'platform_admin/announcement.html', ctx(
        request, 'management:announcements', item=item, errors=errors, post=request.POST if errors else None,
        audiences=Announcement.Audience.choices, countries=Country.objects.all(), languages=settings.LANGUAGES,
        audience_count=stats.suppress(audience_count) if audience_count is not None else None,
        v={f: (request.POST.get(f, '') if errors else (getattr(item, f, '') or '')) for f in (
            'title', 'message', 'title_ru', 'message_ru', 'title_tg', 'message_tg', 'audience', 'audience_language')},
        previews=[(code, name, item.text_for(code)) for code, name in settings.LANGUAGES] if item else []))


@admin_view('view_notifications_ops')
def notifications(request):
    if request.method == 'POST':
        _post_action(request, services.retry_failed_deliveries,
                     lambda n: gettext('%(count)s delivery(ies) queued again.') % {'count': n}, request.user,
                     request.POST.get('reason'), request=request)
        return redirect('management:notifications')
    return render(request, 'platform_admin/notifications.html', ctx(request, 'management:notifications',
                                                                    data=stats.notification_ops()))


@admin_view('view_ai_ops')
def ai(request):
    return render(request, 'platform_admin/ai.html', ctx(request, 'management:ai', data=stats.ai_ops()))


@admin_view('view_analytics')
def analytics(request):
    months = stats.registrations_by_month(12)
    peak = max([n for _, n in months] + [1])
    from django.conf import settings
    languages = dict(settings.LANGUAGES)
    return render(request, 'platform_admin/analytics.html', ctx(
        request, 'management:analytics', months=[(m, n, round(n * 100 / peak)) for m, n in months],
        active_months=stats.active_by_month(6), countries=stats.distribution('country__name'),
        cities=stats.distribution('city__name'),
        langs=[(languages.get(c, c), n) for c, n in stats.distribution('language')],
        modules=stats.module_usage(), providers=stats.provider_stats(), tickets=stats.ticket_stats(),
        notif=stats.notification_ops(), ai=stats.ai_ops(), min_group=stats.MIN_GROUP))


# ---------------------------------------------------------------- audit
A = AuditLog.Action
SECURITY_ACTIONS = [A.LOGIN, A.LOGIN_FAILED, A.LOGOUT, A.REGISTER, A.PASSWORD_CHANGE, A.PASSWORD_RESET_REQUEST,
                    A.PASSWORD_RESET_COMPLETE, A.ADMIN_ACCESS, A.ADMIN_DENIED, A.ROLE_CHANGE, A.ACCOUNT_STATUS,
                    A.SESSIONS_REVOKED, A.MODERATION, A.DIRECTORY_CHANGE, A.CONFIG_CHANGE, A.ANNOUNCEMENT,
                    A.SUPPORT_TICKET, A.ADMIN_EXPORT, A.NOTIFICATION_RETRY, A.VERIFICATION, A.PROVIDER,
                    A.REPORT_EXPORT, A.FAMILY_DENIED]
# Only these metadata keys are ever shown or exported (never values of medical records).
SAFE_META = ('step', 'reason', 'target', 'capability', 'added', 'removed', 'decision', 'flag', 'enabled', 'count',
             'ticket', 'application', 'model', 'object', 'visible', 'active', 'status', 'fields', 'recipients',
             'announcement', 'sessions_removed', 'method', 'review', 'doctor', 'clinic', 'directory_report',
             'source_reference', 'format', 'path', 'kind')


def _audit_qs(request):
    qs = AuditLog.objects.filter(action__in=SECURITY_ACTIONS).select_related('user')
    if request.GET.get('action') in SECURITY_ACTIONS:
        qs = qs.filter(action=request.GET['action'])
    actor = (request.GET.get('actor') or '').strip()[:120]
    if actor:
        qs = qs.filter(user__email__icontains=actor)
    for key, lookup in (('from', 'created_at__date__gte'), ('to', 'created_at__date__lte')):
        d = parse_date(request.GET.get(key) or '')
        if d:
            qs = qs.filter(**{lookup: d})
    return qs


def safe_meta(metadata):
    return {k: v for k, v in (metadata or {}).items() if k in SAFE_META}


@admin_view('view_audit')
def audit(request):
    page, query = paginate(request, _audit_qs(request), 50)
    rows = [(e, safe_meta(e.metadata)) for e in page]
    return render(request, 'platform_admin/audit.html', ctx(
        request, 'management:audit', page=page, query=query, rows=rows,
        actions=[(a, AuditLog.Action(a).label) for a in SECURITY_ACTIONS]))


def csv_cell(value):
    from apps.analytics.csv_export import safe
    return safe('' if value is None else str(value))


@admin_view('export_audit')
def audit_export(request):
    rows = _audit_qs(request)[:5000]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['time_utc', 'action', 'actor', 'ip', 'metadata'])
    for e in rows:
        writer.writerow([csv_cell(e.created_at.isoformat()), csv_cell(e.action), csv_cell(e.user.email if e.user else ''),
                         csv_cell(e.ip_address or ''), csv_cell(safe_meta(e.metadata))])
    log_action(A.ADMIN_EXPORT, request=request, user=request.user, kind='audit_csv', count=len(rows))
    response = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="myhealth-audit.csv"'
    response['Cache-Control'] = 'no-store'
    return response


# ---------------------------------------------------------------- system & translations
@admin_view('view_config')
def system(request):
    if request.method == 'POST':
        _post_action(request, services.set_flag, gettext('Feature flag changed.'), request.user,
                     request.POST.get('key'), request.POST.get('enabled') == '1', request.POST.get('reason'),
                     request.POST.get('password'), request=request)
        return redirect('management:system')
    from .models import FeatureFlag
    rows = {f.key: f for f in FeatureFlag.objects.select_related('updated_by')}
    flags = [(k, label, services.flag_enabled(k), rows.get(k)) for k, (_, label) in services.FLAGS.items()]
    return render(request, 'platform_admin/system.html', ctx(request, 'management:system', cfg=stats.configuration(),
                                                             flags=flags))


@admin_view('view_translations')
def translations(request):
    lang = request.GET.get('missing', '')
    return render(request, 'platform_admin/translations.html', ctx(
        request, 'management:translations', languages=stats.translations(), missing=stats.missing_entries(lang),
        missing_lang=lang, glossary=stats.glossary_text()))
