from django.conf import settings
from django.db import connection
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class StatusView(APIView):
    """Public liveness check for the web app and future mobile clients.

    Returns no user or medical data.
    """

    permission_classes = [AllowAny]

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
            database = 'ok'
        except Exception:  # pragma: no cover - only on a broken DB
            database = 'error'

        return Response({
            'service': settings.SITE_NAME,
            'version': settings.APP_VERSION,
            'api_version': 'v1',
            'database': database,
        })
