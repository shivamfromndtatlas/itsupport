"""Role checks for endpoints that used to be open to every logged-in user."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.allocation.models import AssetAllocation
from apps.employees.models import Employee
from apps.inventory.models import Asset, AssetType, SoftwareLicense
from apps.onboarding.models import NewJoinerRequest
from apps.organisations.models import Organisation, OrganisationLocation
from apps.sop.models import SOP, SOPCategory, SOPExecution


class RolePermissionTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.users = {
            role: User.objects.create_user(
                email=f'{role}@example.com', password='pass1234', full_name=role.title(), role=role,
            )
            for role in ('super_admin', 'hr', 'it_specialist', 'employee')
        }
        self.org = Organisation.objects.create(name='Client', address='a', city='c', country='India')
        self.location = OrganisationLocation.objects.create(organisation=self.org, name='HQ')
        self.employee = Employee.objects.create(
            employee_id='E-1', full_name='Alice', official_email='alice@example.com', contact_number='12345',
        )
        asset_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        self.asset = Asset.objects.create(asset_id='LAP-1', asset_type=asset_type, status='available')
        self.allocation = AssetAllocation.objects.create(
            asset=self.asset, employee=self.employee, assigned_by=self.users['super_admin'],
            assigned_date='2026-11-01', status='active',
        )
        self.license = SoftwareLicense.objects.create(
            software_name='Office', total_seats=5, available_seats=5, license_key='KEY-123',
        )
        self.joiner = NewJoinerRequest.objects.create(
            full_name='New Person', employee_id='E-9', personal_email='new@example.com',
            contact_number='999', complete_address='1 Road', designation='Dev',
            date_of_joining='2026-12-01', submitted_by=self.users['hr'],
        )

    def as_role(self, role):
        client = APIClient()
        if role:
            client.force_authenticate(user=self.users[role])
        return client

    def test_qr_scan_requires_staff_login(self):
        url = f'/api/allocation/scan/{self.allocation.qr_uuid}/'
        self.assertEqual(self.as_role(None).get(url).status_code, 401)
        self.assertEqual(self.as_role('employee').get(url).status_code, 403)
        self.assertEqual(self.as_role('hr').get(url).status_code, 200)

    def test_employee_role_cannot_read_staff_records(self):
        client = self.as_role('employee')
        for url in (
            '/api/employees/',
            f'/api/employees/{self.employee.id}/dashboard/',
            '/api/onboarding/',
            f'/api/onboarding/{self.joiner.id}/',
            '/api/allocation/assets/',
            '/api/allocation/licenses/',
            '/api/inventory/assets/',
            '/api/inventory/software-licenses/',
        ):
            with self.subTest(url=url):
                self.assertEqual(client.get(url).status_code, 403)

    def test_hr_can_still_read_staff_records(self):
        client = self.as_role('hr')
        for url in ('/api/employees/', f'/api/employees/{self.employee.id}/dashboard/', '/api/onboarding/'):
            with self.subTest(url=url):
                self.assertEqual(client.get(url).status_code, 200)

    def test_onboarding_edit_and_delete_need_hr_and_a_pending_request(self):
        url = f'/api/onboarding/{self.joiner.id}/'
        self.assertEqual(self.as_role('employee').patch(url, {'designation': 'X'}, format='json').status_code, 403)
        self.assertEqual(self.as_role('employee').delete(url).status_code, 403)
        self.assertEqual(self.as_role('it_specialist').delete(url).status_code, 403)

        NewJoinerRequest.objects.filter(pk=self.joiner.pk).update(status='confirmed')
        self.assertEqual(self.as_role('hr').patch(url, {'designation': 'X'}, format='json').status_code, 400)
        self.assertEqual(self.as_role('hr').delete(url).status_code, 400)
        self.assertTrue(NewJoinerRequest.objects.filter(pk=self.joiner.pk).exists())

    def test_organisation_locations_are_super_admin_only(self):
        base = f'/api/organisations/{self.org.id}/locations/'
        for role in ('employee', 'hr', 'it_specialist'):
            client = self.as_role(role)
            with self.subTest(role=role):
                self.assertEqual(client.post(f'{base}add/', {'name': 'New'}, format='json').status_code, 403)
                self.assertEqual(
                    client.patch(f'{base}{self.location.id}/edit/', {'name': 'X'}, format='json').status_code, 403,
                )
                self.assertEqual(client.delete(f'{base}{self.location.id}/').status_code, 403)
        self.assertTrue(OrganisationLocation.objects.filter(pk=self.location.pk, name='HQ').exists())

    def test_licence_keys_are_hidden_from_non_it_roles(self):
        hr_rows = self.as_role('hr').get('/api/inventory/software-licenses/').data
        it_rows = self.as_role('it_specialist').get('/api/inventory/software-licenses/').data
        self.assertNotIn('license_key', hr_rows[0])
        self.assertEqual(it_rows[0]['license_key'], 'KEY-123')

    def test_vendor_lookups_are_it_only(self):
        url = f'/api/inventory/assets/{self.asset.id}/refresh-support-info/'
        self.assertEqual(self.as_role('employee').post(url).status_code, 403)
        self.assertEqual(self.as_role('hr').post(url).status_code, 403)
        self.assertEqual(
            self.as_role('hr').get(f'/api/inventory/assets/{self.asset.id}/device-dashboard/').status_code, 403,
        )

    def test_sop_executions_are_it_only_and_status_is_read_only(self):
        category = SOPCategory.objects.create(name='Onboarding')
        sop = SOP.objects.create(name='Laptop setup', category=category)
        execution = SOPExecution.objects.create(sop=sop, started_by=self.users['it_specialist'])
        url = f'/api/sop/executions/{execution.id}/'

        self.assertEqual(self.as_role('employee').get('/api/sop/executions/').status_code, 403)
        self.assertEqual(self.as_role('employee').patch(url, {'status': 'completed'}, format='json').status_code, 403)

        response = self.as_role('it_specialist').patch(url, {'status': 'completed'}, format='json')
        self.assertEqual(response.status_code, 200)
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'in_progress')

    def test_named_sop_routes_are_reachable(self):
        # The SOP router used to register '' first, so /categories/ resolved
        # as an SOP detail lookup and 404'd.
        self.assertEqual(self.as_role('it_specialist').get('/api/sop/categories/').status_code, 200)
