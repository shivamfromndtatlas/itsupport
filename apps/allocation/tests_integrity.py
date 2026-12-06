from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.allocation.models import AssetAllocation, LicenseAllocation
from apps.employees.models import Employee
from apps.inventory.models import Asset, AssetType, SoftwareLicense


class AllocationIntegrityTestBase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(
            email='admin@example.com', password='pass1234', full_name='Admin', role='super_admin',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.asset_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        self.asset = Asset.objects.create(asset_id='LAP-001', asset_type=self.asset_type, status='available')
        self.alice = Employee.objects.create(employee_id='E-1', full_name='Alice', official_email='alice@example.com')
        self.bob = Employee.objects.create(employee_id='E-2', full_name='Bob', official_email='bob@example.com')

    def allocate(self, asset, employee):
        return self.client.post(
            '/api/allocation/assets/',
            {'asset': asset.id, 'employee': employee.id, 'assigned_date': '2026-11-01'},
            format='json',
        )


class AssetAllocationIntegrityTests(AllocationIntegrityTestBase):
    def test_allocation_marks_asset_assigned_even_with_stale_availability_attribute(self):
        # Asset.save() wrote "In Stock" into attribute 10 on creation; that
        # stale value used to snap the status straight back to 'available'.
        self.assertEqual(self.asset.attribute_values.get('10'), 'In Stock')

        response = self.allocate(self.asset, self.alice)

        self.assertEqual(response.status_code, 201, response.data)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'assigned')
        self.assertEqual(self.asset.attribute_values.get('10'), 'Issued')

    def test_asset_cannot_be_allocated_twice(self):
        self.assertEqual(self.allocate(self.asset, self.alice).status_code, 201)

        response = self.allocate(self.asset, self.bob)

        self.assertEqual(response.status_code, 400)
        self.assertIn('already allocated to Alice', str(response.data))
        self.assertEqual(AssetAllocation.objects.filter(asset=self.asset, status='active').count(), 1)

    def test_retired_asset_cannot_be_allocated(self):
        self.asset.set_status('retired')
        self.asset.save()

        response = self.allocate(self.asset, self.alice)

        self.assertEqual(response.status_code, 400)
        self.assertIn('retired', str(response.data))

    def test_recovered_asset_can_be_allocated_again(self):
        allocation_id = self.allocate(self.asset, self.alice).data['id']
        recover = self.client.post(f'/api/allocation/assets/{allocation_id}/recover/', {'condition': 'Good'}, format='json')
        self.assertEqual(recover.status_code, 200)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, 'available')

        self.assertEqual(self.allocate(self.asset, self.bob).status_code, 201)

    def test_recover_twice_is_rejected(self):
        allocation_id = self.allocate(self.asset, self.alice).data['id']
        url = f'/api/allocation/assets/{allocation_id}/recover/'
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 200)

        self.assertEqual(self.client.post(url, {}, format='json').status_code, 400)

    def test_changing_the_asset_of_an_allocation_is_rejected(self):
        allocation_id = self.allocate(self.asset, self.alice).data['id']
        other = Asset.objects.create(asset_id='LAP-002', asset_type=self.asset_type, status='available')

        response = self.client.patch(f'/api/allocation/assets/{allocation_id}/', {'asset': other.id}, format='json')

        self.assertEqual(response.status_code, 400)

    def test_deleting_an_employee_with_allocation_history_is_refused(self):
        self.allocate(self.asset, self.alice)

        response = self.client.delete(f'/api/employees/{self.alice.id}/')

        self.assertEqual(response.status_code, 409)
        self.assertTrue(Employee.objects.filter(pk=self.alice.pk).exists())
        self.assertEqual(AssetAllocation.objects.filter(employee=self.alice).count(), 1)

    def test_deleting_an_asset_type_with_assets_is_refused(self):
        response = self.client.delete(f'/api/inventory/asset-types/{self.asset_type.id}/')

        self.assertEqual(response.status_code, 409)
        self.assertTrue(Asset.objects.filter(pk=self.asset.pk).exists())


class LicenseSeatIntegrityTests(AllocationIntegrityTestBase):
    def setUp(self):
        super().setUp()
        self.license = SoftwareLicense.objects.create(
            software_name='Office', total_seats=2, available_seats=2, license_key='SECRET-KEY',
        )

    def allocate_license(self, employee):
        return self.client.post(
            '/api/allocation/licenses/',
            {'license': self.license.id, 'employee': employee.id, 'assigned_date': '2026-11-01'},
            format='json',
        )

    def seats(self):
        self.license.refresh_from_db()
        return self.license.available_seats

    def test_allocate_and_revoke_move_one_seat(self):
        allocation_id = self.allocate_license(self.alice).data['id']
        self.assertEqual(self.seats(), 1)

        self.client.post(f'/api/allocation/licenses/{allocation_id}/revoke/')

        self.assertEqual(self.seats(), 2)

    def test_same_employee_cannot_get_the_same_licence_twice(self):
        self.assertEqual(self.allocate_license(self.alice).status_code, 201)

        response = self.allocate_license(self.alice)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.seats(), 1)

    def test_no_seats_left_is_rejected(self):
        self.allocate_license(self.alice)
        self.allocate_license(self.bob)
        carol = Employee.objects.create(employee_id='E-3', full_name='Carol', official_email='carol@example.com')

        response = self.allocate_license(carol)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.seats(), 0)

    def test_deleting_an_active_licence_allocation_returns_its_seat(self):
        allocation_id = self.allocate_license(self.alice).data['id']

        response = self.client.delete(f'/api/allocation/licenses/{allocation_id}/')

        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.seats(), 2)

    def test_deleting_a_revoked_allocation_does_not_add_a_seat(self):
        allocation_id = self.allocate_license(self.alice).data['id']
        self.client.post(f'/api/allocation/licenses/{allocation_id}/revoke/')

        self.client.delete(f'/api/allocation/licenses/{allocation_id}/')

        self.assertEqual(self.seats(), 2)

    def test_revoke_never_raises_seats_above_total(self):
        allocation_id = self.allocate_license(self.alice).data['id']
        SoftwareLicense.objects.filter(pk=self.license.pk).update(available_seats=2)  # corrupted counter

        self.client.post(f'/api/allocation/licenses/{allocation_id}/revoke/')

        self.assertEqual(self.seats(), 2)

    def test_changing_the_licence_of_an_allocation_is_rejected(self):
        allocation_id = self.allocate_license(self.alice).data['id']
        other = SoftwareLicense.objects.create(software_name='Zoom', total_seats=5, available_seats=5)

        response = self.client.patch(f'/api/allocation/licenses/{allocation_id}/', {'license': other.id}, format='json')

        self.assertEqual(response.status_code, 400)

    def test_editing_total_seats_recomputes_available_seats(self):
        self.allocate_license(self.alice)

        response = self.client.patch(f'/api/inventory/software-licenses/{self.license.id}/', {'total_seats': 5}, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.seats(), 4)

    def test_total_seats_cannot_drop_below_active_allocations(self):
        self.allocate_license(self.alice)
        self.allocate_license(self.bob)

        response = self.client.patch(f'/api/inventory/software-licenses/{self.license.id}/', {'total_seats': 1}, format='json')

        self.assertEqual(response.status_code, 400)
        self.license.refresh_from_db()
        self.assertEqual(self.license.total_seats, 2)

    def test_deleting_a_licence_with_allocation_history_is_refused(self):
        self.allocate_license(self.alice)

        response = self.client.delete(f'/api/inventory/software-licenses/{self.license.id}/')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(LicenseAllocation.objects.filter(license_id=self.license.id).count(), 1)
