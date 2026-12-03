"""Family Health API (/api/v1/family/…). Session auth + CSRF like the rest of
the API; PUT is not allowed (PATCH). Objects of other people → 404 without
detail. To act in a family member's medical profile on the medical APIs, send
the header ``X-Profile-Id: <member id>`` (see docs/api.md)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.health.models import HealthProfile

from . import services
from .models import FamilyAccess, FamilyInvitation, FamilyMember
from django.utils.translation import gettext


def _account(request):
    return getattr(request._request, 'account', request.user)


def _errors(exc):
    if hasattr(exc, 'message_dict'):
        return ValidationError(exc.message_dict)
    return ValidationError({'detail': exc.messages})


def member_data(access):
    m = access.member
    health = HealthProfile.objects.filter(user=m.profile_user).first()
    return {'id': m.pk, 'full_name': m.full_name, 'date_of_birth': m.date_of_birth, 'age': m.age,
            'relationship': m.relationship, 'kind': m.kind, 'role': access.role,
            'authority_basis': m.authority_basis, 'authority_confirmed_at': m.authority_confirmed_at,
            'authority_verified': False,
            'has_photo': bool(m.photo), 'archived': m.is_archived,
            'health': ({'sex': health.sex, 'blood_type': health.blood_type,
                        'blood_type_confirmed': health.blood_type_confirmed, 'allergies': health.allergies,
                        'chronic_conditions': health.chronic_conditions} if health else None)}


def _summary_data(s):
    return {
        'upcoming': [{'id': d.pk, 'medication': d.medication.display_name, 'scheduled_for': d.scheduled_for}
                     for d in s['upcoming']],
        'intake': [{'id': d.pk, 'medication': d.medication.display_name, 'scheduled_for': d.scheduled_for,
                    'status': d.status,
                    'recorded_by': (None if not d.recorded_by_id else
                                    'self' if d.recorded_by_id == d.user_id else d.recorded_by.display_name)}
                   for d in s['intake']],
        'intake_counts': s['intake_counts'],
        'blood_pressure': [{'value': m.display_value, 'measured_at': m.measured_at} for m in s['blood_pressure']],
        'lab_reports': [{'id': r.pk, 'title': r.display_title, 'collected_on': r.collected_on} for r in s['lab_reports']],
        'prescriptions': [{'id': p.pk, 'title': p.display_title, 'issued_on': p.issued_on} for p in s['prescriptions']],
        'note': 'Facts entered by people only; no health scores or risk classifications.',
    }


class MemberViewSet(viewsets.ViewSet):
    """members/ GET, POST · members/{id}/ GET, PATCH · {id}/archive/ · {id}/restore/ ·
    {id}/overview/ · {id}/access/"""

    permission_classes = [permissions.IsAuthenticated]

    def _access(self, request, pk):
        access = services.access_for(_account(request), pk)
        if access is None:
            raise NotFound()
        return access

    def list(self, request):
        return Response({'results': [member_data(a) for a in services.accessible(_account(request))]})

    def retrieve(self, request, pk=None):
        return Response(member_data(self._access(request, pk)))

    def create(self, request):
        data = dict(request.data.items()) if hasattr(request.data, 'items') else {}
        from .forms import NewMemberForm
        data.setdefault('timezone', _account(request).timezone)
        if data.get('authority_confirmed') is True:
            data['authority_confirmed'] = 'on'
        form = NewMemberForm(data)
        if not form.is_valid():
            raise ValidationError(form.errors)
        try:
            with transaction.atomic():
                member = services.create_member(_account(request), form.cleaned_data, request=request._request)
        except DjangoValidationError as exc:
            raise _errors(exc)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response(member_data(services.access_for(_account(request), member.pk)), status=status.HTTP_201_CREATED)

    def partial_update(self, request, pk=None):
        access = self._access(request, pk)
        member = access.member
        from .forms import LinkedMemberForm, MemberForm
        current = {'full_name': member.full_name, 'date_of_birth': member.date_of_birth.isoformat(),
                   'relationship': member.relationship, 'timezone': member.profile_user.timezone}
        health = HealthProfile.objects.filter(user=member.profile_user).first()
        if health:
            current.update({f: getattr(health, f) for f in services.HEALTH_FIELDS})
        data = {**current, **{k: v for k, v in request.data.items() if not isinstance(v, (dict, list))}}
        form = (LinkedMemberForm if member.is_linked else MemberForm)(data)
        if not form.is_valid():
            raise ValidationError(form.errors)
        try:
            services.update_member(_account(request), member, form.cleaned_data, request=request._request)
        except DjangoValidationError as exc:
            raise _errors(exc)
        except services.PermissionDenied:
            raise NotFound() if access.role == FamilyAccess.Role.VIEWER else ValidationError(
                {'detail': gettext('You cannot edit this profile.')})
        return Response(member_data(self._access(request, pk)))

    @action(detail=True, methods=['post'])
    def archive(self, request, pk=None):
        member = self._access(request, pk).member
        try:
            services.archive_member(_account(request), member, request=request._request)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'archived': True})

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        account = _account(request)
        member = FamilyMember.objects.filter(pk=pk).first()
        if member is None:
            raise NotFound()
        try:
            services.restore_member(account, member, request=request._request)
        except services.FamilyError:
            raise NotFound()
        return Response({'archived': False})

    @action(detail=True, methods=['get'])
    def overview(self, request, pk=None):
        access = self._access(request, pk)
        return Response({'member': member_data(access),
                         'summary': _summary_data(services.profile_summary(access.member.profile_user))})

    @action(detail=True, methods=['get'])
    def access(self, request, pk=None):
        access = self._access(request, pk)
        account = _account(request)
        rows = FamilyAccess.objects.filter(member=access.member).select_related('grantee')
        return Response({'results': [access_data(r, account) for r in rows]})


def access_data(row, account):
    return {'id': row.pk, 'member': row.member_id, 'grantee': row.grantee.display_name,
            'is_you': row.grantee_id == account.pk, 'role': row.role, 'status': row.status,
            'granted_at': row.granted_at, 'revoked_at': row.revoked_at,
            'can_export': row.role == 'owner' or row.can_export,          # Stage 16 (additive field)
            'can_manage': services.can_manage_access(account, row)}


class InvitationViewSet(viewsets.ViewSet):
    """invitations/ GET (sent + received), POST · invitations/accept/ · reject/ ·
    invitations/{id}/cancel/. The plain token is returned once, on creation."""

    permission_classes = [permissions.IsAuthenticated]

    def _data(self, i):
        return {'id': i.pk, 'kind': i.kind, 'member': i.member_id, 'recipient_email': i.recipient_email,
                'requested_role': i.requested_role, 'relationship': i.relationship or None,
                'status': 'expired' if i.status == 'pending' and i.is_expired else i.status,
                'expires_at': i.expires_at, 'created_at': i.created_at}

    def list(self, request):
        account = _account(request)
        return Response({
            'sent': [self._data(i) for i in FamilyInvitation.objects.filter(inviter=account)[:100]],
            'received': [{'id': i.pk, 'kind': i.kind, 'from': i.inviter.display_name,
                          'member': i.member.full_name if i.member_id else None, 'requested_role': i.requested_role,
                          'expires_at': i.expires_at} for i in services.received_invitations(account)]})

    def create(self, request):
        account = _account(request)
        kind = request.data.get('kind')
        try:
            if kind == FamilyInvitation.Kind.SHARE_PROFILE:
                access = services.access_for(account, request.data.get('member'))
                if access is None:
                    raise NotFound()
                invitation, token = services.invite_to_share(account, access.member, request.data.get('email'),
                                                             request.data.get('role'), request=request._request)
            elif kind == FamilyInvitation.Kind.REQUEST_ACCESS:
                invitation, token = services.request_access(account, request.data.get('email'), request.data.get('role'),
                                                            request.data.get('relationship'), request=request._request)
            else:
                raise ValidationError({'kind': gettext('Use share_profile or request_access.')})
        except DjangoValidationError as exc:
            raise _errors(exc)
        except services.PermissionDenied:
            raise NotFound()
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({**self._data(invitation), 'token': token,
                         'note': 'The token is shown only now. MY HEALTH does not send emails.'},
                        status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'])
    def accept(self, request):
        if request.data.get('consent') is not True:
            raise ValidationError({'consent': gettext('Explicit consent is required: send "consent": true.')})
        try:
            member = services.accept_invitation(_account(request), str(request.data.get('token') or ''),
                                                request=request._request)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'accepted': True, 'member': member.pk})

    @action(detail=False, methods=['post'])
    def reject(self, request):
        try:
            services.reject_invitation(_account(request), str(request.data.get('token') or ''), request=request._request)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'rejected': True})

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        invitation = FamilyInvitation.objects.filter(pk=pk, inviter=_account(request)).first()
        if invitation is None:
            raise NotFound()
        try:
            services.cancel_invitation(_account(request), invitation, request=request._request)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'cancelled': True})


class AccessViewSet(viewsets.ViewSet):
    """access/ GET — rows I hold + rows on MY data · access/{id}/ PATCH {"role"} ·
    access/{id}/revoke/ POST."""

    permission_classes = [permissions.IsAuthenticated]

    def _row(self, request, pk):
        account = _account(request)
        row = FamilyAccess.objects.select_related('member', 'grantee').filter(pk=pk).first()
        if row is None:
            raise NotFound()
        visible = (row.grantee_id == account.pk or row.member.profile_user_id == account.pk
                   or FamilyAccess.objects.filter(member=row.member, grantee=account, role='owner',
                                                  status='granted').exists())
        if not visible:
            raise NotFound()
        return row

    def list(self, request):
        account = _account(request)
        held = FamilyAccess.objects.filter(grantee=account).select_related('member', 'grantee')
        on_me = services.shared_with_me_data(account)
        return Response({'held': [access_data(r, account) for r in held],
                         'on_my_data': [access_data(r, account) for r in on_me]})

    def partial_update(self, request, pk=None):
        row = self._row(request, pk)
        try:
            if 'can_export' in request.data:                        # Stage 16: separate export permission
                services.set_export_permission(_account(request), row, request.data.get('can_export') in (True, 'true', '1', 1),
                                               request=request._request)
            if 'role' in request.data or 'can_export' not in request.data:
                services.change_role(_account(request), row, request.data.get('role'), request=request._request)
        except DjangoValidationError as exc:
            raise _errors(exc)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        row.refresh_from_db()
        return Response(access_data(row, _account(request)))

    @action(detail=True, methods=['post'])
    def revoke(self, request, pk=None):
        row = self._row(request, pk)
        try:
            services.revoke_access(_account(request), row, request=request._request)
        except services.FamilyError as exc:
            raise ValidationError({'detail': str(exc)})
        return Response({'revoked': True})
