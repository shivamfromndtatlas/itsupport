from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.integrations.models import SureMDMConnection
from apps.integrations.suremdm import SureMDMClient, SureMDMError

from .models import SoftwareLicense

LICENSE_RESPONSE = {
    'licensedetails': [{
        'DeviceCount': '100',
        'Purchased': '12/08/2025 08:07:35',
        'ExpiryDate': '12/16/2099 00:00:00',
        'LicenseID': '105355',
        'ProductType': 'Device',
        'IsTrial': '0',
        'LicenseStatus': 'Licensed',
    }],
}


class MDMLicenseSyncTests(TestCase):
    def setUp(self):
        cache.clear()
        self.license = SoftwareLicense.objects.create(
            software_name='SureMDM', total_seats=50, available_seats=50,
            expiry_date=date(2026, 12, 9), status='revoked', license_key='KEEP-ME',
        )
        self.other = SoftwareLicense.objects.create(software_name='Zoom', total_seats=5, available_seats=5)
        SureMDMConnection.objects.create(username='u', password='p', api_key='k')
        user = get_user_model().objects.create_user(email='it@example.com', password='x', role='it_specialist')
        self.client = APIClient()
        self.client.force_authenticate(user)
        patcher = patch.object(SureMDMClient, 'get', return_value=(200, LICENSE_RESPONSE))
        self.get = patcher.start()
        self.addCleanup(patcher.stop)
        # Device seat usage is covered elsewhere; keep it out of these tests.
        devices = patch.object(SureMDMClient, 'list_devices', return_value=[])
        devices.start()
        self.addCleanup(devices.stop)

    def sync(self):
        response = self.client.post('/api/inventory/software-licenses/sync-mdm/')
        self.assertEqual(response.status_code, 200, response.data)
        self.license.refresh_from_db()
        return response.data

    def test_sync_copies_mdm_licence_details(self):
        self.sync()
        self.get.assert_called_with('license')
        self.assertEqual(self.license.total_seats, 100)
        self.assertEqual(self.license.expiry_date, date(2099, 12, 16))
        self.assertEqual(self.license.purchase_date, date(2025, 12, 8))
        self.assertEqual(self.license.license_type, 'subscription')
        self.assertEqual(self.license.status, 'active')
        self.assertEqual(self.license.license_key, 'KEEP-ME')
        self.other.refresh_from_db()
        self.assertEqual(self.other.total_seats, 5)

    def test_manual_edit_is_kept_across_syncs(self):
        self.sync()
        response = self.client.patch(
            f'/api/inventory/software-licenses/{self.license.id}/',
            {'total_seats': 120, 'expiry_date': '2099-12-16', 'software_name': 'SureMDM'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['mdm_sync']['overrides'], ['total_seats'])

        self.sync()
        self.assertEqual(self.license.total_seats, 120)

        # Setting it back to the MDM value hands it back to the sync.
        response = self.client.patch(
            f'/api/inventory/software-licenses/{self.license.id}/', {'total_seats': 100}, format='json',
        )
        self.assertEqual(response.data['mdm_sync']['overrides'], [])

    def test_list_reports_sync_state(self):
        response = self.client.get('/api/inventory/software-licenses/')
        self.assertEqual(response.status_code, 200)
        rows = response.data['results'] if isinstance(response.data, dict) else response.data
        by_name = {row['software_name']: row for row in rows}
        self.assertEqual(by_name['SureMDM']['mdm_sync']['source'], 'SureMDM')
        self.assertEqual(by_name['SureMDM']['total_seats'], 100)
        self.assertIsNone(by_name['Zoom']['mdm_sync'])

    def test_expired_licence_marked_expired(self):
        expired = {'licensedetails': [{**LICENSE_RESPONSE['licensedetails'][0], 'ExpiryDate': '01/01/2020 00:00:00'}]}
        self.get.return_value = (200, expired)
        self.sync()
        self.assertEqual(self.license.status, 'expired')

    def test_api_failure_reported_and_record_untouched(self):
        self.get.side_effect = SureMDMError('Could not reach SureMDM')
        response = self.client.post('/api/inventory/software-licenses/sync-mdm/')
        self.assertEqual(response.status_code, 502)
        self.license.refresh_from_db()
        self.assertEqual(self.license.total_seats, 50)
        # The list view never fails because the MDM is down.
        self.assertEqual(self.client.get('/api/inventory/software-licenses/').status_code, 200)


class TrellixLicenseSyncTests(TestCase):
    """Trellix has no licence API: the record is created and tracks seat usage only."""

    def setUp(self):
        cache.clear()
        from apps.integrations.models import TrellixConnection
        from apps.integrations.trellix import TrellixClient
        from apps.organisations.models import Organisation

        from .models import Asset, AssetType

        self.org = Organisation.objects.create(name='Atlas')
        laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        Asset.objects.create(asset_id='LAP1', asset_type=laptop, status='assigned')
        Asset.objects.create(asset_id='LAP2', asset_type=laptop, status='available')
        TrellixConnection.objects.create(client_id='c', client_secret='s', api_key='k')
        user = get_user_model().objects.create_user(email='it2@example.com', password='x', role='it_specialist')
        self.client = APIClient()
        self.client.force_authenticate(user)
        devices = [
            {'id': '1', 'name': 'LAP1', 'systemSerialNumber': '', 'agentVersion': '5.8', 'managed': '1'},
            {'id': '2', 'name': 'LAP2', 'systemSerialNumber': '', 'agentVersion': '5.8', 'managed': '1'},
            {'id': '3', 'name': 'NOAGENT', 'systemSerialNumber': '', 'agentVersion': '', 'managed': '0'},
        ]
        patcher = patch.object(TrellixClient, 'list_devices', return_value=devices)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sync_creates_trellix_record_with_usage_and_manual_cap(self):
        response = self.client.post('/api/inventory/software-licenses/sync-mdm/')
        self.assertEqual(response.status_code, 200, response.data)
        result = response.data['results'][0]
        self.assertTrue(result['created'])
        self.assertFalse(result['licence_api'])

        trellix = SoftwareLicense.objects.get(software_name='Trellix')
        self.assertEqual(trellix.total_seats, 0)
        self.assertEqual(list(trellix.organisations.all()), [self.org])

        rows = self.client.get('/api/inventory/software-licenses/').data
        rows = rows['results'] if isinstance(rows, dict) else rows
        row = next(item for item in rows if item['software_name'] == 'Trellix')
        self.assertFalse(row['mdm_sync']['licence_api'])
        self.assertEqual(row['used_seats'], 2)
        self.assertEqual((row['device_usage']['issued'], row['device_usage']['not_issued']), (1, 1))

        # Seat cap entered by hand; it is not an override because Trellix reports none.
        response = self.client.patch(f'/api/inventory/software-licenses/{trellix.id}/', {'total_seats': 50}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['available_seats'], 48)
        self.assertEqual(response.data['mdm_sync']['overrides'], [])

        stats = self.client.get('/api/inventory/assets/dashboard-stats/').data
        usage = next(item for item in stats['license_usage'] if item['software_name'] == 'Trellix')
        self.assertEqual(usage['sync']['source'], 'Trellix')
        self.assertEqual((usage['used_seats'], usage['total_seats']), (2, 50))

        # A second sync does not create another record.
        self.client.post('/api/inventory/software-licenses/sync-mdm/')
        self.assertEqual(SoftwareLicense.objects.filter(software_name='Trellix').count(), 1)

    def test_uncapped_licence_left_out_of_seat_totals(self):
        self.client.post('/api/inventory/software-licenses/sync-mdm/')
        totals = self.client.get('/api/inventory/assets/dashboard-stats/').data['software_licenses']
        self.assertEqual((totals['total_seats'], totals['used_seats']), (0, 0))
