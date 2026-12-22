from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.integrations.models import DellSupportConnection

from . import warranty
from .models import Asset, AssetAttribute, AssetSupportInfo, AssetType
from .vendor_support import VendorSupportError, asset_supports_vendor_lookup, detect_manufacturer


class WarrantyTestBase(TestCase):
    def setUp(self):
        self.laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        self.screen = AssetType.objects.create(name='Extended Screen', asset_type='hardware')
        self.arm = AssetType.objects.create(name='Monitor Arm', asset_type='hardware')
        self.bag = AssetType.objects.create(name='Bagpack', asset_type='hardware')
        self.phone = AssetType.objects.create(name='Mobile Phone', asset_type='hardware')
        brand = AssetAttribute.objects.create(name='Brand')
        self.brand_key = str(brand.id)
        user = get_user_model().objects.create_user(email='it@example.com', password='x', role='it_specialist')
        self.client = APIClient()
        self.client.force_authenticate(user)


class LookupScopeTests(WarrantyTestBase):
    def test_screens_are_looked_up_but_monitor_arms_are_not(self):
        screen = Asset.objects.create(asset_id='SCR4321', asset_type=self.screen)
        arm = Asset.objects.create(asset_id='ARM1', asset_type=self.arm)
        self.assertTrue(asset_supports_vendor_lookup(screen))
        self.assertFalse(asset_supports_vendor_lookup(arm))

    def test_brand_attribute_keyed_by_id_identifies_the_maker(self):
        screen = Asset.objects.create(asset_id='SCR4321', asset_type=self.screen, attribute_values={self.brand_key: 'Dell'})
        self.assertEqual(detect_manufacturer(screen), 'dell')


class WarrantyRowsTests(WarrantyTestBase):
    def test_lists_devices_only_and_prefers_manual_entry(self):
        today = timezone.localdate()
        dell = Asset.objects.create(asset_id='ABC1234', asset_type=self.laptop, vendor='Dell')
        AssetSupportInfo.objects.create(
            asset=dell, manufacturer='dell', fetch_status='success',
            warranty={'plan': 'ProSupport', 'end_date': (today + timedelta(days=400)).isoformat()},
        )
        lenovo = Asset.objects.create(asset_id='PF0DEMO1', asset_type=self.laptop, vendor='Lenovo')
        AssetSupportInfo.objects.create(
            asset=lenovo, manufacturer='lenovo', fetch_status='error', fetch_error='HTTP 403',
            manual_plan='3Y Premier', manual_end_date=today + timedelta(days=30),
        )
        Asset.objects.create(asset_id='PHONE1', asset_type=self.phone, warranty_expiry=today - timedelta(days=1))
        Asset.objects.create(asset_id='BAG1', asset_type=self.bag)

        rows = {row['asset_id']: row for row in warranty.warranty_rows()}
        self.assertEqual(set(rows), {'ABC1234', 'PF0DEMO1', 'PHONE1'})
        self.assertEqual((rows['ABC1234']['warranty_plan'], rows['ABC1234']['warranty_state']), ('ProSupport', 'active'))
        self.assertEqual(
            (rows['PF0DEMO1']['warranty_plan'], rows['PF0DEMO1']['source'], rows['PF0DEMO1']['warranty_state']),
            ('3Y Premier', 'manual', 'expiring'),
        )
        self.assertEqual((rows['PHONE1']['source'], rows['PHONE1']['warranty_state']), ('asset_record', 'expired'))

    def test_manual_endpoint_sets_and_clears(self):
        asset = Asset.objects.create(asset_id='PF0DEMO1', asset_type=self.laptop, vendor='Lenovo')
        url = f'/api/inventory/warranty/{asset.pk}/manual/'
        response = self.client.patch(url, {'manual_plan': 'Depot', 'manual_end_date': '2028-03-01'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['warranty_plan'], response.data['warranty_end_date']), ('Depot', '2028-03-01'))
        response = self.client.patch(url, {'manual_plan': '', 'manual_end_date': ''}, format='json')
        self.assertEqual(response.data['warranty_end_date'], None)
        self.assertEqual(self.client.patch(url, {'manual_end_date': '01/03/2028'}, format='json').status_code, 400)

    def test_list_needs_staff(self):
        employee = get_user_model().objects.create_user(email='e@example.com', password='x', role='employee')
        client = APIClient()
        client.force_authenticate(employee)
        self.assertEqual(client.get('/api/inventory/warranty/').status_code, 403)
        self.assertEqual(self.client.get('/api/inventory/warranty/').status_code, 200)


class SyncTests(WarrantyTestBase):
    def setUp(self):
        super().setUp()
        DellSupportConnection.objects.create(client_id='id', client_secret='secret')

    def test_dell_tags_are_looked_up_in_one_batch(self):
        first = Asset.objects.create(asset_id='AAA1111', asset_type=self.laptop, vendor='Dell')
        second = Asset.objects.create(asset_id='BBB2222', asset_type=self.screen, attribute_values={self.brand_key: 'Dell'})
        client = MagicMock()
        client.asset_entitlements.return_value = [
            {'serviceTag': 'AAA1111', 'productLineDescription': 'LATITUDE 5440', 'entitlements': [
                {'serviceLevelDescription': 'ProSupport', 'startDate': '2025-01-01T00:00:00Z', 'endDate': '2028-01-01T00:00:00Z'},
            ]},
            {'serviceTag': 'BBB2222', 'invalid': True, 'entitlements': []},
        ]
        with patch('apps.integrations.views.get_dell_client', return_value=client):
            summary = warranty.sync_all_warranties()
        client.asset_entitlements.assert_called_once()
        self.assertEqual(sorted(client.asset_entitlements.call_args[0][0]), ['AAA1111', 'BBB2222'])
        self.assertEqual((summary['dell']['succeeded'], summary['dell']['failed']), (1, 1))
        first_info = AssetSupportInfo.objects.get(asset=first)
        self.assertEqual((first_info.fetch_status, first_info.warranty['end_date']), ('success', '2028-01-01'))
        self.assertEqual(AssetSupportInfo.objects.get(asset=second).fetch_status, 'error')

    def test_a_failed_refresh_keeps_the_earlier_warranty(self):
        asset = Asset.objects.create(asset_id='PF0DEMO1', asset_type=self.laptop, vendor='Lenovo')
        AssetSupportInfo.objects.create(
            asset=asset, manufacturer='lenovo', fetch_status='success',
            warranty={'plan': 'Premier', 'end_date': '2028-07-28'},
        )
        with patch.object(warranty, 'fetch_lenovo_support', side_effect=VendorSupportError('HTTP 403')), \
                patch.object(warranty, 'LENOVO_PAUSE_SECONDS', 0):
            warranty.sync_all_warranties()
        info = AssetSupportInfo.objects.get(asset=asset)
        self.assertEqual(info.fetch_status, 'success')
        self.assertIn('Latest refresh failed', info.fetch_error)
        row = warranty.warranty_rows()[0]
        self.assertEqual(row['warranty_end_date'], date(2028, 7, 28).isoformat())

    def test_only_missing_skips_devices_already_found(self):
        asset = Asset.objects.create(asset_id='AAA1111', asset_type=self.laptop, vendor='Dell')
        AssetSupportInfo.objects.create(asset=asset, manufacturer='dell', fetch_status='success', warranty={})
        client = MagicMock()
        with patch('apps.integrations.views.get_dell_client', return_value=client):
            summary = warranty.sync_all_warranties(only_missing=True)
        self.assertEqual(summary['total'], 0)
        client.asset_entitlements.assert_not_called()
