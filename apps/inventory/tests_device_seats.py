from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.integrations.models import SureMDMConnection, TrellixConnection
from apps.integrations.suremdm import SureMDMClient, SureMDMError
from apps.integrations.trellix import TrellixClient, TrellixError

from .models import Asset, AssetType, SoftwareLicense


def device(device_id, name, serial=''):
    return {'DeviceID': device_id, 'DeviceName': name, 'SerialNumber': serial}


class DeviceSeatUsageTests(TestCase):
    def setUp(self):
        cache.clear()
        laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        self.issued = Asset.objects.create(asset_id='LAP0', asset_type=laptop, status='assigned')
        Asset.objects.create(asset_id='STOCK1', asset_type=laptop, status='available', serial_number='N/A')
        Asset.objects.create(asset_id='NOMDM', asset_type=laptop, status='assigned')
        SoftwareLicense.objects.create(software_name='SureMDM', total_seats=10, available_seats=9)
        SoftwareLicense.objects.create(software_name='Zoom', total_seats=5, available_seats=3)
        self.connection = SureMDMConnection.objects.create(username='u', password='p', api_key='k')
        user = get_user_model().objects.create_user(
            email='it@example.com', password='x', role='it_specialist',
        )
        self.client = APIClient()
        self.client.force_authenticate(user)
        patcher = patch.object(SureMDMClient, 'list_devices', return_value=[
            device('1', 'LAPO'),             # issued, O/0 mix-up
            device('2', 'STOCK1'),           # not issued
            device('3', 'UNKNOWN', 'N/A'),   # must not match STOCK1's N/A serial
            device('4', 'LAP0'),             # same laptop enrolled again
        ])
        self.list_devices = patcher.start()
        self.addCleanup(patcher.stop)

    def stats(self):
        response = self.client.get('/api/inventory/assets/dashboard-stats/')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def usage(self, data):
        return {item['software_name']: item for item in data['license_usage']}

    def test_seats_follow_enrolled_devices(self):
        data = self.stats()
        mdm = self.usage(data)['SureMDM']
        self.assertEqual((mdm['used_seats'], mdm['available_seats']), (4, 6))
        breakdown = {k: mdm['device_usage'][k] for k in ('issued', 'not_issued', 'not_in_register', 'duplicate')}
        self.assertEqual(breakdown, {'issued': 1, 'not_issued': 1, 'not_in_register': 1, 'duplicate': 1})
        self.assertEqual(self.usage(data)['Zoom']['used_seats'], 2)
        self.assertIsNone(self.usage(data)['Zoom']['device_usage'])
        self.assertEqual(data['software_licenses']['used_seats'], 6)

    def test_other_screens_agree(self):
        licenses = self.client.get('/api/inventory/software-licenses/').data
        rows = licenses['results'] if isinstance(licenses, dict) else licenses
        mdm = next(row for row in rows if row['software_name'] == 'SureMDM')
        self.assertEqual((mdm['used_seats'], mdm['available_seats']), (4, 6))
        overview = self.client.get('/api/dashboard/overview/').data
        self.assertEqual(overview['inventory']['licenses']['used_seats'], 6)

    def test_recovering_a_laptop_shows_without_a_new_sync(self):
        self.stats()
        self.issued.set_status('available')
        self.issued.save()
        usage = self.usage(self.stats())['SureMDM']['device_usage']
        self.assertEqual((usage['issued'], usage['not_issued']), (0, 2))
        self.assertEqual(self.list_devices.call_count, 1)

    def test_api_failure_keeps_last_snapshot_and_backs_off(self):
        self.stats()
        SureMDMConnection.objects.update(device_snapshot_at=timezone.now() - timedelta(hours=1))
        self.list_devices.side_effect = SureMDMError('down')
        self.assertEqual(self.usage(self.stats())['SureMDM']['used_seats'], 4)
        self.stats()
        self.assertEqual(self.list_devices.call_count, 2)

    def test_falls_back_to_allocations_when_never_synced(self):
        self.list_devices.side_effect = SureMDMError('down')
        mdm = self.usage(self.stats())['SureMDM']
        self.assertEqual(mdm['used_seats'], 1)
        self.assertIsNone(mdm['device_usage'])

    def add_trellix(self):
        SoftwareLicense.objects.create(software_name='Trellix Endpoint Security', total_seats=20, available_seats=20)
        TrellixConnection.objects.create(client_id='c', client_secret='s', api_key='k')
        # What "Sync assets" on the Trellix page leaves behind for an unknown device.
        Asset.objects.create(
            asset_id='TRELLIX-4', serial_number='DESK9', vendor='Trellix', status='available',
            asset_type=AssetType.objects.create(name='Trellix Endpoint', asset_type='hardware'),
        )

    def trellix_device(self, device_id, host, serial, agent='5.8'):
        return {'id': device_id, 'name': host, 'systemSerialNumber': serial, 'agentVersion': agent, 'managed': '1'}

    def test_trellix_seats_match_on_serial_and_skip_agentless_systems(self):
        self.add_trellix()
        with patch.object(TrellixClient, 'list_devices', return_value=[
            self.trellix_device('1', 'ANN-PC', 'LAP0'),
            self.trellix_device('2', 'OLD-ANN-PC', 'LAP0'),
            self.trellix_device('3', 'SPARE', 'STOCK1'),
            self.trellix_device('4', 'DESKTOP-9', 'DESK9'),
            self.trellix_device('5', 'DESKTOP-9-OLD', 'DESK9'),
            self.trellix_device('6', 'NEVER-REPORTED', '', agent=''),
        ]):
            usages = self.usage(self.stats())
        trellix = usages['Trellix Endpoint Security']
        self.assertEqual((trellix['used_seats'], trellix['available_seats']), (5, 15))
        keys = ('source', 'issued', 'not_issued', 'not_in_register', 'duplicate', 'no_agent')
        self.assertEqual([trellix['device_usage'][k] for k in keys], ['Trellix', 1, 1, 1, 2, 1])
        self.assertEqual(usages['SureMDM']['used_seats'], 4)

    def test_one_vendor_failing_does_not_affect_the_other(self):
        self.add_trellix()
        with patch.object(TrellixClient, 'list_devices', side_effect=TrellixError('down')):
            usages = self.usage(self.stats())
        self.assertIsNone(usages['Trellix Endpoint Security']['device_usage'])
        self.assertEqual(usages['SureMDM']['used_seats'], 4)
