from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.allocation.models import AssetAllocation
from apps.employees.models import Employee
from apps.inventory.models import Asset, AssetType, SoftwareLicense
from apps.organisations.models import Organisation

from .answers import answer


class AssistantTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='it@example.com', password='x', role='it_specialist')
        laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        screen = AssetType.objects.create(name='Extended Screen', asset_type='hardware')
        AssetType.objects.create(name='Monitor Arm', asset_type='hardware')
        for index in range(3):
            Asset.objects.create(asset_id=f'STOCK{index}', asset_type=laptop, status='available')
        self.issued = Asset.objects.create(asset_id='LAP1234', asset_type=laptop, status='assigned')
        Asset.objects.create(asset_id='SCR1', asset_type=screen, status='available')
        Organisation.objects.create(name='Base', address='a', city='c', country='x', is_base=True)
        self.employee = Employee.objects.create(full_name='Alex Sample', official_email='p@example.com', status='active')
        AssetAllocation.objects.create(
            asset=self.issued, employee=self.employee, assigned_by=self.user, assigned_date='2026-01-04', status='active',
        )
        SoftwareLicense.objects.create(software_name='Zoom', total_seats=10, available_seats=4)

    def test_counts_laptops_in_stock(self):
        result = answer('How many laptops do I have in my stock?')
        self.assertEqual(result.text, 'You have 3 laptops in stock, out of 4 in total.')

    def test_screens_do_not_include_monitor_arms(self):
        self.assertIn('1 monitor in stock', answer('how many monitors are available?').text)

    def test_who_has_and_what_has(self):
        self.assertIn('assigned to Alex Sample', answer('Who has LAP1234?').text)
        result = answer('What devices does Alex Sample have?')
        self.assertEqual(result.items[0]['label'], 'Laptop LAP1234')

    def test_licences_and_employees(self):
        self.assertIn('6 of 10 seats used, 4 left', answer('How many Zoom licences are left?').text)
        self.assertIn('1 current employee', answer('how many employees do we have').text)

    def test_unknown_questions_get_examples(self):
        result = answer('what is the weather like?')
        self.assertEqual(result.intent, 'unknown')
        self.assertTrue(result.items)

    def test_endpoint_is_staff_only(self):
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post('/api/assistant/ask/', {'question': 'how many laptops in stock'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('3 laptops', response.data['text'])
        hr = get_user_model().objects.create_user(email='hr@example.com', password='x', role='hr')
        warranty = {'question': 'how many laptops are out of warranty'}
        self.assertIn('out of warranty', client.post('/api/assistant/ask/', warranty, format='json').data['text'])
        client.force_authenticate(hr)
        self.assertIn('only available to IT', client.post('/api/assistant/ask/', warranty, format='json').data['text'])
        employee = get_user_model().objects.create_user(email='e@example.com', password='x', role='employee')
        client.force_authenticate(employee)
        self.assertEqual(client.post('/api/assistant/ask/', {'question': 'hi'}, format='json').status_code, 403)
