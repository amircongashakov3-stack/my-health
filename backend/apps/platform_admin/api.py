"""Administrative REST API (/api/v1/management/). Session auth + CSRF, GET/POST only (PUT is
never allowed), every endpoint checks its own capability, fields are read explicitly (no mass
assignment), and no response contains medical records."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.audit import log_action
from apps.core.models import AuditLog

from . import rbac, services, stats
from .models import SupportTicket
from .views import SECURITY_ACTIONS, safe_meta

User = get_user_model()


def _cap_permission(cap):
    class HasCapability(BasePermission):
        def has_permission(self, request, view):
            ok = rbac.has_cap(request.user, cap)
            if not ok and request.user.is_authenticated:
                log_action(AuditLog.Action.ADMIN_DENIED, request=request._request, user=request.user, capability=cap,
                           path=request.path[:120])
            return ok
    return HasCapability


def admin_api(cap, methods=('GET',)):
    def decorator(fn):
        return api_view(list(methods))(permission_classes([IsAuthenticated, _cap_permission(cap)])(fn))
    return decorator


def _page(request, qs, serialize, size=25):
    paginator = PageNumberPagination()
    paginator.page_size = size
    items = paginator.paginate_queryset(qs, request)
    return paginator.get_paginated_response([serialize(x) for x in items])


def _run(fn, *args, ok_status=status.HTTP_200_OK, **kwargs):
    try:
        result = fn(*args, **kwargs)
    except PermissionDenied as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
    except ValidationError as exc:
        return Response(getattr(exc, 'message_dict', {'detail': exc.messages}), status=status.HTTP_400_BAD_REQUEST)
    except services.AdminError as exc:
        return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
    except Exception as exc:
        if exc.__class__.__name__ in ('DoctorsError', 'Forbidden', 'Conflict'):
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        raise
    return Response({'ok': True, 'result': result if isinstance(result, (int, type(None))) else None},
                    status=ok_status)


def user_json(u):
    """Non-medical account data only. Never passwords, hashes, sessions or tokens."""
    return {'id': u.pk, 'email': u.email, 'first_name': u.first_name, 'last_name': u.last_name,
            'is_active': u.is_active, 'country': u.country.code if u.country_id else None,
            'city': u.city.name if u.city_id else None, 'language': u.language,
            'date_joined': u.date_joined.isoformat(), 'last_login': u.last_login.isoformat() if u.last_login else None,
            'roles': rbac.roles_of(u)}


@admin_api('view_dashboard')
def overview(request):
    data = stats.overview()
    data['countries'] = dict(zip(('active', 'total'), data['countries']))
    data['cities'] = dict(zip(('active', 'total'), data['cities']))
    data['pharmacies'] = dict(zip(('real', 'demo'), data['pharmacies']))
    data['doctors'] = dict(zip(('real', 'demo', 'verified_real'), data['doctors']))
    data['clinics'] = dict(zip(('real', 'demo'), data['clinics']))
    data['registrations_by_month'] = stats.registrations_by_month(12)
    data['definitions'] = {k: str(v) for k, v in stats.DEFINITIONS.items()}
    return Response(data)


@admin_api('view_users')
def users(request):
    qs = services.admin_accounts().select_related('country', 'city').prefetch_related('groups').order_by('-date_joined')
    q = (request.query_params.get('q') or '').strip()[:80]
    if q:
        qs = qs.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    if request.query_params.get('status') in ('active', 'suspended'):
        qs = qs.filter(is_active=request.query_params['status'] == 'active')
    if (request.query_params.get('country') or '').isdigit():
        qs = qs.filter(country_id=int(request.query_params['country']))
    return _page(request, qs, user_json)


@admin_api('view_users')
def user(request, pk):
    return Response(user_json(get_object_or_404(services.admin_accounts(), pk=pk)))


@admin_api('view_users', methods=('POST',))
def user_action(request, pk, action):
    target = get_object_or_404(services.admin_accounts(), pk=pk)
    d, r = request.data, request._request
    actions = {
        'suspend': lambda: services.suspend(request.user, target, d.get('reason'), d.get('password'), request=r),
        'reactivate': lambda: services.reactivate(request.user, target, d.get('reason'), d.get('password'), request=r),
        'revoke-sessions': lambda: services.revoke_user_sessions(request.user, target, d.get('reason'), request=r),
        'roles': lambda: services.set_roles(request.user, target, d.get('roles') or [], d.get('reason'),
                                            d.get('password'), request=r),
    }
    if action not in actions:
        raise NotFound()
    return _run(actions[action])


@admin_api('view_users')
def roles(request):
    return Response({'roles': {k: {'label': str(v[0]), 'capabilities': v[1]} for k, v in rbac.ROLES.items()},
                     'assignable_by_you': services.assignable_roles(request.user)})


@admin_api('manage_providers')
def applications(request):
    from apps.doctors.models import ProviderApplication
    qs = ProviderApplication.objects.select_related('specialty')
    if request.query_params.get('status') in ProviderApplication.Status.values:
        qs = qs.filter(status=request.query_params['status'])
    return _page(request, qs, lambda a: {
        'id': a.pk, 'full_name': a.full_name, 'specialty': a.specialty.code if a.specialty_id else None,
        'licence_reference': a.licence_reference, 'status': a.status, 'created_at': a.created_at.isoformat(),
        'reviewed_at': a.reviewed_at.isoformat() if a.reviewed_at else None})


@admin_api('manage_providers', methods=('POST',))
def application_decide(request, pk):
    from apps.doctors.models import ProviderApplication
    item = get_object_or_404(ProviderApplication, pk=pk)
    return _run(services.decide_application, request.user, item, request.data.get('decision'),
                request.data.get('reason'), request=request._request)


def _directory_json(o):
    return {'id': o.pk, 'name': getattr(o, 'full_name', None) or o.name, 'source_kind': o.source.kind,
            'is_demo': o.source.kind == 'demo', 'verification_status': o.verification_status, 'is_active': o.is_active}


@admin_api('manage_providers')
def doctors(request):
    from apps.doctors.models import Doctor
    return _page(request, Doctor.objects.select_related('source').order_by('full_name'), _directory_json)


@admin_api('manage_providers')
def clinics(request):
    from apps.doctors.models import Clinic
    return _page(request, Clinic.objects.select_related('source').order_by('name'), _directory_json)


@admin_api('manage_providers', methods=('POST',))
def provider_action(request, kind, pk, action):
    from apps.doctors.models import Clinic, Doctor
    obj = get_object_or_404(Doctor if kind == 'doctors' else Clinic, pk=pk)
    d = request.data
    if action == 'visibility':
        return _run(services.set_visibility, request.user, obj, bool(d.get('visible')), d.get('reason'),
                    'manage_providers', request=request._request)
    if action == 'verification':
        return _run(services.set_verification, request.user, obj, bool(d.get('verify')), d.get('method'),
                    d.get('reference'), d.get('reason'), request=request._request)
    raise NotFound()


@admin_api('manage_directory')
def pharmacies(request):
    from apps.pharmacies.models import Pharmacy
    return _page(request, Pharmacy.objects.select_related('source', 'city').order_by('name'), lambda p: {
        'id': p.pk, 'name': p.name, 'city': p.city.name, 'source_kind': p.source.kind,
        'is_demo': p.source.kind == 'demo', 'is_active': p.is_active})


@admin_api('manage_directory', methods=('POST',))
def pharmacy_visibility(request, pk):
    from apps.pharmacies.models import Pharmacy
    obj = get_object_or_404(Pharmacy, pk=pk)
    return _run(services.set_visibility, request.user, obj, bool(request.data.get('visible')),
                request.data.get('reason'), 'manage_directory', request=request._request)


@admin_api('manage_geography')
def geography(request, kind):
    from apps.accounts.models import City, Country
    if kind not in ('countries', 'cities'):
        raise NotFound()
    if kind == 'countries':
        return _page(request, Country.objects.order_by('name'), lambda c: {
            'id': c.pk, 'code': c.code, 'name': c.name, 'is_active': c.is_active}, size=100)
    return _page(request, City.objects.select_related('country').order_by('country__name', 'name'), lambda c: {
        'id': c.pk, 'name': c.name, 'country': c.country.code, 'timezone': c.timezone, 'is_active': c.is_active},
        size=100)


@admin_api('manage_geography', methods=('POST',))
def geography_active(request, kind, pk):
    from apps.accounts.models import City, Country
    if kind not in ('countries', 'cities'):
        raise NotFound()
    obj = get_object_or_404(Country if kind == 'countries' else City, pk=pk)
    return _run(services.set_geo_active, request.user, obj, bool(request.data.get('active')),
                request.data.get('reason'), request=request._request)


def ticket_json(t, *, staff=True):
    data = {'reference': t.reference, 'category': t.category, 'subject': t.subject, 'status': t.status,
            'priority': t.priority, 'created_at': t.created_at.isoformat(), 'updated_at': t.updated_at.isoformat(),
            'closed_at': t.closed_at.isoformat() if t.closed_at else None}
    if staff:
        data['assigned_to'] = t.assigned_to_id
    return data


@admin_api('handle_tickets')
def tickets(request):
    qs = SupportTicket.objects.all()
    if request.query_params.get('status') in SupportTicket.Status.values:
        qs = qs.filter(status=request.query_params['status'])
    return _page(request, qs, ticket_json)


@admin_api('handle_tickets', methods=('GET', 'POST'))
def ticket(request, reference, action=None):
    item = get_object_or_404(SupportTicket, reference=reference)
    if request.method == 'GET':
        data = ticket_json(item)
        data['message'] = item.message
        data['messages'] = [{'from_staff': m.from_staff, 'internal': m.is_internal, 'body': m.body,
                             'created_at': m.created_at.isoformat()} for m in item.messages.all()]
        return Response(data)
    d, r = request.data, request._request
    if action == 'reply':
        return _run(services.reply, request.user, item, d.get('body'), internal=bool(d.get('internal')), request=r,
                    ok_status=status.HTTP_201_CREATED)
    if action == 'update':
        assignee = None
        if 'assigned_to' in d:
            assignee = User.objects.filter(pk=d['assigned_to']).first() if d['assigned_to'] else ''
        return _run(services.update_ticket, request.user, item, status=d.get('status'), priority=d.get('priority'),
                    assignee=assignee, request=r)
    raise NotFound()


@admin_api('moderate_content')
def reviews(request):
    from apps.doctors.models import Review
    qs = Review.objects.order_by('-created_at')
    if request.query_params.get('status') in Review.Status.values:
        qs = qs.filter(status=request.query_params['status'])
    # the review text is public content written for the directory; the patient is never named
    return _page(request, qs, lambda v: {'id': v.pk, 'doctor': v.doctor_id, 'rating': v.rating, 'comment': v.comment,
                                         'status': v.status, 'created_at': v.created_at.isoformat()})


@admin_api('moderate_content', methods=('POST',))
def review_decide(request, pk):
    from apps.doctors.models import Review
    item = get_object_or_404(Review, pk=pk)
    return _run(services.moderate_review, request.user, item, request.data.get('decision'),
                request.data.get('reason'), request=request._request)


@admin_api('view_notifications_ops')
def notifications(request):
    data = stats.notification_ops()
    last = data.pop('last_run')
    data['by_channel'] = [list(x) for x in data['by_channel']]
    data['last_run'] = {'started_at': last.started_at.isoformat(), 'ok': last.ok} if last else None
    return Response(data)


@admin_api('retry_notifications', methods=('POST',))
def notifications_retry(request):
    return _run(services.retry_failed_deliveries, request.user, request.data.get('reason'), request=request._request)


@admin_api('manage_announcements', methods=('GET',))
def announcements(request):
    from apps.notifications.models import Announcement
    return _page(request, Announcement.objects.order_by('-created_at'), lambda a: {
        'id': a.pk, 'title': a.title, 'state': a.state, 'audience': a.audience,
        'publish_at': a.publish_at.isoformat() if a.publish_at else None,
        'expires_at': a.expires_at.isoformat() if a.expires_at else None,
        'published_at': a.published_at.isoformat() if a.published_at else None})


@admin_api('manage_announcements', methods=('POST',))
def announcement_publish(request, pk):
    from apps.notifications.models import Announcement
    item = get_object_or_404(Announcement, pk=pk)
    return _run(services.publish_announcement, request.user, item, request.data.get('password'),
                request=request._request)


@admin_api('view_ai_ops')
def ai(request):
    data = stats.ai_ops()
    data['models'] = [list(x) for x in data['models']]
    return Response(data)


@admin_api('view_audit')
def audit(request):
    qs = AuditLog.objects.filter(action__in=SECURITY_ACTIONS).select_related('user')
    if request.query_params.get('action') in SECURITY_ACTIONS:
        qs = qs.filter(action=request.query_params['action'])
    return _page(request, qs, lambda e: {'id': e.pk, 'action': e.action, 'actor': e.user.email if e.user else None,
                                         'created_at': e.created_at.isoformat(), 'metadata': safe_meta(e.metadata)},
                 size=50)


@admin_api('view_config')
def system_health(request):
    cfg = stats.configuration()
    return Response(cfg)


@admin_api('view_config', methods=('GET', 'POST'))
def feature_flags(request, key=None):
    if request.method == 'GET':
        return Response({k: services.flag_enabled(k) for k in services.FLAGS})
    return _run(services.set_flag, request.user, key, bool(request.data.get('enabled')), request.data.get('reason'),
                request.data.get('password'), request=request._request)


# ---------------------------------------------------------------- user side: /api/v1/support/
@api_view(['GET', 'POST'])
def my_tickets(request):
    account = getattr(request._request, 'account', None) or request.user
    if request.method == 'POST':
        try:
            item = services.create_ticket(account, request.data.get('category'), request.data.get('subject'),
                                          request.data.get('message'), request=request._request)
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        except (PermissionDenied, services.AdminError) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(ticket_json(item, staff=False), status=status.HTTP_201_CREATED)
    return Response([ticket_json(t, staff=False) for t in SupportTicket.objects.filter(requester=account)])


@api_view(['GET', 'POST'])
def my_ticket(request, reference):
    account = getattr(request._request, 'account', None) or request.user
    item = SupportTicket.objects.filter(reference=reference, requester=account).first()
    if item is None:
        raise NotFound()
    if request.method == 'POST':
        try:
            services.reply(account, item, request.data.get('body'), request=request._request)
        except ValidationError as exc:
            return Response({'detail': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        except (PermissionDenied, services.AdminError) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({'ok': True}, status=status.HTTP_201_CREATED)
    data = ticket_json(item, staff=False)
    data['message'] = item.message
    data['replies'] = [{'from_staff': m.from_staff, 'body': m.body, 'created_at': m.created_at.isoformat()}
                       for m in item.messages.filter(is_internal=False)]
    return Response(data)
