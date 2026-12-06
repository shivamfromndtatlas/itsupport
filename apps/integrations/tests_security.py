from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.activity_log.models import ActivityLog
from apps.integrations.fields import PREFIX, decrypt_value, encrypt_value
from apps.integrations.http_utils import same_origin_url, upstream_error_detail
from apps.integrations.models import SureMDMConnection, TrellixConnection
from apps.integrations.suremdm import SureMDMClient
from apps.integrations.trellix import TrellixClient


def raw_column(table, column, pk):
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT {column} FROM {table} WHERE id = %s', [pk])
        return cursor.fetchone()[0]


class EncryptedCredentialTests(TestCase):
    def test_credentials_are_encrypted_in_the_database_and_plain_in_python(self):
        conn = SureMDMConnection.objects.create(username='u', password='hunter2', api_key='key-abc')

        stored = raw_column('suremdm_connections', 'password', conn.pk)
        self.assertTrue(stored.startswith(PREFIX))
        self.assertNotIn('hunter2', stored)
        self.assertEqual(SureMDMConnection.objects.get(pk=conn.pk).password, 'hunter2')

    def test_legacy_plaintext_values_still_read(self):
        conn = SureMDMConnection.objects.create(username='u', password='x', api_key='y')
        with connection.cursor() as cursor:
            cursor.execute('UPDATE suremdm_connections SET api_key = %s WHERE id = %s', ['plain-old', conn.pk])

        self.assertEqual(SureMDMConnection.objects.get(pk=conn.pk).api_key, 'plain-old')

    def test_blank_values_stay_blank(self):
        self.assertEqual(encrypt_value(''), '')
        self.assertIsNone(encrypt_value(None))
        self.assertEqual(decrypt_value(encrypt_value('s3cret')), 's3cret')


class ConnectionUrlGuardTests(TestCase):
    def setUp(self):
        admin = get_user_model().objects.create_user(
            email='it@example.com', password='pass1234', full_name='IT', role='it_specialist',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=admin)
        SureMDMConnection.objects.create(
            base_url='https://suremdm.42gears.com/api', username='u', password='pw', api_key='key',
        )

    def post(self, data):
        return self.client.post('/api/integrations/suremdm/connection/', data, format='json')

    def test_moving_to_another_host_requires_re_entering_secrets(self):
        response = self.post({'base_url': 'https://attacker.example/api', 'password': '', 'api_key': ''})

        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.data)
        self.assertIn('api_key', response.data)
        self.assertEqual(SureMDMConnection.objects.get().base_url, 'https://suremdm.42gears.com/api')

    def test_moving_host_with_fresh_secrets_is_allowed(self):
        response = self.post({'base_url': 'https://other.42gears.com/api', 'password': 'new-pw', 'api_key': 'new-key'})

        self.assertEqual(response.status_code, 200, response.data)

    def test_same_host_edits_keep_stored_secrets(self):
        response = self.post({'base_url': 'https://suremdm.42gears.com/api/', 'username': 'renamed'})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(SureMDMConnection.objects.get().password, 'pw')

    def test_non_https_urls_are_rejected(self):
        for url in ('http://suremdm.42gears.com/api', 'file:///etc/passwd', 'ftp://host/x', 'https://user:pw@host/api'):
            with self.subTest(url=url):
                self.assertEqual(self.post({'base_url': url, 'password': 'p', 'api_key': 'k'}).status_code, 400)

    @patch.object(SureMDMClient, 'apply_job')
    def test_deploy_is_recorded_in_the_activity_log(self, apply_job):
        response = self.client.post(
            '/api/integrations/suremdm/deploy/', {'job_id': 'job-7', 'device_ids': ['d1', 'd2']}, format='json',
        )

        self.assertEqual(response.status_code, 200)
        entry = ActivityLog.objects.get(metadata__job_id='job-7')
        self.assertEqual(entry.metadata['device_ids'], ['d1', 'd2'])
        self.assertEqual(entry.metadata['outcome'], 'queued')


class UpstreamResponseHandlingTests(SimpleTestCase):
    def test_json_error_message_is_kept(self):
        self.assertEqual(upstream_error_detail('{"error": {"message": "Bad tenant"}}'), 'Bad tenant')

    def test_html_bodies_are_never_echoed(self):
        detail = upstream_error_detail('<html><body>internal admin panel</body></html>', 'Forbidden')
        self.assertEqual(detail, 'Forbidden')

    def test_long_messages_are_truncated(self):
        self.assertEqual(len(upstream_error_detail('{"message": "%s"}' % ('x' * 5000))), 300)

    def test_pagination_links_must_stay_on_the_configured_host(self):
        base = 'https://api.manage.trellix.com/'
        self.assertEqual(
            same_origin_url(base, '/epo/v2/events?page[cursor]=abc'),
            'https://api.manage.trellix.com/epo/v2/events?page[cursor]=abc',
        )
        self.assertIsNone(same_origin_url(base, 'https://evil.example/steal'))
        self.assertIsNone(same_origin_url(base, 'http://api.manage.trellix.com/x'))

    def test_trellix_does_not_follow_off_host_next_links(self):
        client = TrellixClient(
            base_url='https://api.manage.trellix.com', auth_url='https://iam.example/token',
            client_id='c', client_secret='s', api_key='k',
        )
        page = {'data': [{'id': '1', 'attributes': {}}], 'links': {'next': 'https://evil.example/next'}}
        with patch.object(TrellixClient, 'get', return_value=(200, page)) as get:
            client._paginate_cursor('epo/v2/events')

        self.assertEqual(get.call_count, 1)

    def test_timeouts_become_client_errors(self):
        from apps.integrations.suremdm import SureMDMError

        client = SureMDMClient(base_url='https://suremdm.42gears.com/api', username='u', password='p', api_key='k')
        with patch('apps.integrations.suremdm.build_opener') as opener:
            opener.return_value.open.side_effect = TimeoutError('timed out')
            with self.assertRaises(SureMDMError):
                client.get('device')
