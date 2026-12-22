from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.inventory.models import Asset, AssetSupportInfo, AssetType

from .models import SureMDMConnection, TrellixConnection
from .suremdm import SureMDMClient, SureMDMError
from .trellix import TrellixClient

URL = '/api/integrations/overview/'


class IntegrationsOverviewTests(TestCase):
    def setUp(self):
        cache.clear()
        user = get_user_model().objects.create_user(email='it@example.com', password='x', role='it_specialist')
        self.client = APIClient()
        self.client.force_authenticate(user)
        SureMDMConnection.objects.create(username='u', password='p', api_key='k')
        TrellixConnection.objects.create(client_id='c', client_secret='s', api_key='k')
        recent = (timezone.now() - timedelta(hours=2)).isoformat()
        self.suremdm = patch.object(SureMDMClient, 'list_devices', return_value=[
            {'DeviceID': '1', 'DeviceName': 'LAP1', 'Platform': 'Windows', 'LastTimeStamp': recent},
            {'DeviceID': '2', 'DeviceName': 'LAP2', 'Platform': 'Windows'},
        ])
        self.suremdm_mock = self.suremdm.start()
        self.addCleanup(self.suremdm.stop)
        for name, value in (
            ('list_devices', [
                {'id': '1', 'name': 'A', 'agentVersion': '5.8', 'managed': '1'},
                {'id': '2', 'name': 'B', 'agentVersion': '', 'managed': '1'},
            ]),
            ('list_threat_events', [
                {'id': 'e1', 'attributes': {'targethostname': 'A', 'threatseverity': '2', 'detectedutc': recent}},
            ]),
        ):
            patcher = patch.object(TrellixClient, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def apps(self, refresh=False):
        response = self.client.get(URL + ('?refresh=1' if refresh else ''))
        self.assertEqual(response.status_code, 200, response.data)
        return {app['key']: app for app in response.data['apps']}

    def test_every_app_has_a_section_and_unset_ones_say_so(self):
        apps = self.apps()
        self.assertEqual(list(apps), ['suremdm', 'trellix', 'teamviewer', 'synthesia', 'google_workspace', 'warranty'])
        self.assertTrue(apps['suremdm']['connected'])
        self.assertEqual(apps['suremdm']['metrics']['devices'], 2)
        self.assertEqual(apps['suremdm']['charts']['last_seen'][0], {'name': 'Last 24 hours', 'count': 1})
        self.assertEqual(apps['trellix']['metrics']['with_agent'], 1)
        self.assertEqual(apps['teamviewer']['status'], 'Not set up')
        self.assertFalse(apps['synthesia']['connected'])

    def test_one_failing_app_does_not_break_the_others(self):
        self.suremdm_mock.side_effect = SureMDMError('SureMDM is down')
        apps = self.apps()
        self.assertEqual(apps['suremdm']['status'], 'Error')
        self.assertIn('SureMDM is down', apps['suremdm']['error'])
        self.assertTrue(apps['trellix']['connected'])

    def test_results_are_cached_until_refresh(self):
        self.apps()
        calls = self.suremdm_mock.call_count
        self.apps()
        self.assertEqual(self.suremdm_mock.call_count, calls)
        self.apps(refresh=True)
        self.assertGreater(self.suremdm_mock.call_count, calls)

    def test_warranty_buckets(self):
        laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        today = timezone.localdate()
        for index, end in enumerate((today + timedelta(days=400), today + timedelta(days=20), today - timedelta(days=5))):
            asset = Asset.objects.create(asset_id=f'LT{index}', asset_type=laptop)
            AssetSupportInfo.objects.create(
                asset=asset, manufacturer='dell', fetch_status='success',
                warranty={'end_date': end.isoformat()},
            )
        warranty = self.apps()['warranty']
        self.assertEqual(warranty['metrics'], {
            'assets_checked': 3, 'with_warranty': 3, 'active': 2, 'expiring_90d': 1, 'expired': 1, 'unknown': 0,
        })
        self.assertEqual(warranty['expiring'][0]['days_left'], 20)

    def test_employees_cannot_read_it(self):
        employee = get_user_model().objects.create_user(email='e@example.com', password='x', role='employee')
        self.client.force_authenticate(employee)
        self.assertEqual(self.client.get(URL).status_code, 403)


class GoogleWorkspaceOverviewTests(TestCase):
    def setUp(self):
        cache.clear()
        from unittest.mock import MagicMock

        from .models import DriveShare, DriveSharingScan, GoogleWorkspaceConnection

        user = get_user_model().objects.create_user(email='it@example.com', password='x', role='it_specialist')
        self.client = APIClient()
        self.client.force_authenticate(user)
        connection = GoogleWorkspaceConnection.objects.create(domain='example.com', admin_email='admin@example.com', service_account_json='{}')
        recent = (timezone.now() - timedelta(days=2)).isoformat()
        google = MagicMock()
        google.list_users.return_value = [
            {'id': '1', 'primaryEmail': 'a@example.com', 'isEnrolledIn2Sv': True, 'isAdmin': True,
             'lastLoginTime': recent, 'creationTime': recent},
            {'id': '2', 'primaryEmail': 'b@example.com', 'lastLoginTime': '1970-01-01T00:00:00.000Z'},
            {'id': '3', 'primaryEmail': 'c@example.com', 'suspended': True},
        ]
        google.groups_with_members.return_value = []
        google.list_all_mobile_devices.return_value = [
            {'resourceId': 'm1', 'model': 'Pixel', 'os': 'Android 15', 'type': 'ANDROID', 'lastSync': recent},
        ]
        google.cloud_identity_devices.return_value = {'devices': {}, 'device_users': []}
        patcher = patch('apps.integrations.views_google_workspace.get_google_workspace_client', return_value=google)
        patcher.start()
        self.addCleanup(patcher.stop)

        scan = DriveSharingScan.objects.create(status='completed', finished_at=timezone.now(), users_scanned=3)
        for index, audience in enumerate(('external', 'anyone', 'internal')):
            DriveShare.objects.create(
                scan=scan, connection=connection, file_id=f'f{index}', owner_email='a@example.com', permission_id=str(index),
                permission_type='user', role='reader', audience=audience,
            )

    def test_users_devices_and_sharing(self):
        apps = {app['key']: app for app in self.client.get(URL).data['apps']}
        workspace = apps['google_workspace']
        self.assertTrue(workspace['connected'], workspace.get('error'))
        metrics = workspace['metrics']
        self.assertEqual(
            (metrics['users'], metrics['active_users'], metrics['suspended'], metrics['admins'], metrics['two_sv_enrolled']),
            (3, 2, 1, 1, 1),
        )
        self.assertEqual(metrics['never_signed_in'], 1)
        self.assertEqual(metrics['devices'], 1)
        self.assertEqual(workspace['sharing']['outside_files'], 2)
        self.assertEqual(workspace['sharing']['top_outside_owners'], [{'name': 'a@example.com', 'count': 2}])

    def test_directory_cache_is_shared_with_the_workspace_pages(self):
        from .views_google_workspace import directory_cache_key
        from .models import GoogleWorkspaceConnection

        self.client.get(URL)
        self.assertIsNotNone(cache.get(directory_cache_key(GoogleWorkspaceConnection.objects.get())))
