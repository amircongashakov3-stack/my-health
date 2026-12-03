from django.contrib.auth import logout
from rest_framework import generics, permissions, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.audit import log_action
from apps.core.models import AuditLog

from .models import City, Country
from .serializers import CitySerializer, CountrySerializer, MeSerializer, RegisterSerializer


class RegisterAPIView(generics.CreateAPIView):
    """POST /api/v1/accounts/register/ — create an account.

    The client signs in afterwards; no session is started here.
    """

    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []  # anonymous endpoint, no session needed

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        log_action(AuditLog.Action.REGISTER, request=request, user=user, source='api')
        return Response(MeSerializer(user, context={'request': request}).data,
                        status=status.HTTP_201_CREATED)


class MeAPIView(generics.RetrieveUpdateAPIView):
    """GET / PATCH /api/v1/accounts/me/ — the signed-in user's own profile.

    There is no user id in the URL, so nobody can address another account.
    """

    serializer_class = MeSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_object(self):
        return self.request.user

    def perform_update(self, serializer):
        changed = sorted(serializer.validated_data.keys())
        serializer.save()
        if changed:
            log_action(AuditLog.Action.PROFILE_UPDATE, request=self.request,
                       user=self.request.user, fields=changed, source='api')


class LogoutAPIView(APIView):
    """POST /api/v1/accounts/logout/ — end the current session."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        logout(request)  # fires user_logged_out → audit log
        return Response({'detail': 'Signed out.'}, status=status.HTTP_200_OK)


class CountryListAPIView(generics.ListAPIView):
    """GET /api/v1/accounts/countries/ — reference list (public)."""

    serializer_class = CountrySerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = None
    queryset = Country.objects.filter(is_active=True)   # Stage 15: inactive places are not offered


class CityListAPIView(generics.ListAPIView):
    """GET /api/v1/accounts/cities/?country=TJ — reference list (public)."""

    serializer_class = CitySerializer
    permission_classes = [permissions.AllowAny]
    pagination_class = None

    def get_queryset(self):
        queryset = City.objects.select_related('country').filter(is_active=True, country__is_active=True)
        code = self.request.query_params.get('country')
        if code:
            queryset = queryset.filter(country__code__iexact=code)
        return queryset
