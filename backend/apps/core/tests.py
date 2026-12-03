import os
import unittest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class FoundationTests(TestCase):
    def test_landing_page_renders(self):
        response = self.client.get(reverse('core:landing'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'MY HEALTH')
        self.assertContains(response, 'AI Prescription Scanner')
        self.assertTemplateUsed(response, 'base.html')

    def test_status_api_is_public_and_reports_database(self):
        response = self.client.get(reverse('api:status'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['database'], 'ok')
        self.assertEqual(response.json()['api_version'], 'v1')

    def test_unknown_page_uses_custom_404(self):
        with self.settings(DEBUG=False):
            response = self.client.get('/this-page-does-not-exist/')
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, 'core/404.html')

    @unittest.skipIf(os.environ.get('DB_ENGINE', 'sqlite') != 'sqlite',
                     'Stage 17: PostgreSQL run (development default stays SQLite)')
    def test_database_is_single_sqlite_file(self):
        db = settings.DATABASES['default']
        self.assertEqual(db['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(len(settings.DATABASES), 1)

    def test_custom_user_model_with_unique_email(self):
        User = get_user_model()
        self.assertEqual(User._meta.label, 'accounts.User')
        self.assertTrue(User._meta.get_field('email').unique)

    def test_api_requires_authentication_by_default(self):
        perms = settings.REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES']
        self.assertIn('rest_framework.permissions.IsAuthenticated', perms)


class HttpDemoBannerTests(TestCase):
    """The HTTP demo flag only shows a warning banner; by default it is absent."""

    def test_banner_only_in_http_demo(self):
        from django.test import override_settings
        self.assertNotContains(self.client.get('/'), 'demo-banner')
        with override_settings(HTTP_DEMO=True):
            self.assertContains(self.client.get('/'), 'demo-banner')
