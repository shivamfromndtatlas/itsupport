from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.inventory.models import Asset, AssetType

from .answers import EXAMPLES, answer
from .models import SavedAnswer
from .saved_answers import key_of

URL = '/api/assistant/answers/'


class SavedAnswerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.users = {
            role: users.create_user(email=f'{role}@example.com', password='x', role=role, full_name=f'Test {role}')
            for role in ('super_admin', 'it_specialist', 'hr', 'employee')
        }
        laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        for index in range(2):
            Asset.objects.create(asset_id=f'STOCK{index}', asset_type=laptop, status='available', vendor='Dell')

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.users['super_admin'])

    def save(self, expected=201, **data):
        body = {'question': 'How do I connect to the VPN?', 'answer_type': 'text', 'answer_text': 'Open NetExtender.', **data}
        response = self.client.post(URL, body, format='json')
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def test_wordings_with_the_same_meaning(self):
        self.save(alternatives=['vpn setup steps'])
        for question in ('How do I connect to the VPN?', 'connect to vpn', 'how can I connect my VPN', 'VPN setup steps please'):
            self.assertEqual(answer(question, 'hr').text, 'Open NetExtender.', question)
        self.assertNotEqual(key_of('who has a laptop'), key_of('how many laptops'))
        self.assertNotEqual(key_of('when is payday'), key_of('where is payday'))

    def test_similar_questions_answer_and_distant_ones_are_suggested(self):
        self.save(question='How do I reset my email password?', answer_text='Ask IT.')
        self.assertEqual(answer('how to reset a forgotten email password', 'hr').text, 'Ask IT.')
        result = answer('password expired', 'hr')
        self.assertIn('Did you mean', result.text)
        self.assertEqual(result.items[0]['label'], 'How do I reset my email password?')
        self.assertEqual(answer('what is the weather like', 'hr').items[0]['label'], EXAMPLES[0])

    def test_similar_question_does_not_take_over_live_data(self):
        self.save(question='laptops in stock', answer_text='See the cupboard.')
        self.assertIn('2 Dell laptops in stock', answer('how many dell laptops in stock', 'hr').text)
        self.assertEqual(answer('laptops in stock', 'hr').text, 'See the cupboard.')

    def test_live_data_answer(self):
        self.save(question='Do we have spares?', answer_type='lookup', lookup_question='How many laptops are in stock?',
                  answer_text='Spare laptops:', link_path='/inventory/assets', link_label='Assets')
        result = answer('do we have spares', 'it_specialist')
        self.assertEqual(result.text, 'Spare laptops:\nYou have 2 laptops in stock, out of 2 in total.')
        self.assertEqual(result.items, [{'label': 'Assets', 'detail': '', 'link': '/inventory/assets'}])
        Asset.objects.filter(asset_id='STOCK0').update(status='retired')
        self.assertIn('1 laptop in stock', answer('do we have spares', 'it_specialist').text)

    def test_live_data_keeps_role_limits(self):
        self.save(question='Old machines', answer_type='lookup', lookup_question='How many laptops are out of warranty?')
        self.assertIn('out of warranty', answer('old machines', 'it_specialist').text)
        self.assertIn('only available to', answer('old machines', 'hr').text)

    def test_audience_and_active(self):
        item = self.save(question='Where is the payroll calendar?', answer_text='On the HR drive.', audience='hr',
                         is_suggested=True)
        self.assertEqual(answer('payroll calendar where', 'hr').text, 'On the HR drive.')
        for role in ('it_specialist', None):
            result = answer('Where is the payroll calendar?', role)
            self.assertNotIn('HR drive', result.text)
            self.assertNotIn('payroll', str(result.items))
        for role, shown in (('hr', True), ('it_specialist', False)):
            self.client.force_authenticate(self.users[role])
            examples = self.client.get('/api/assistant/ask/').data['examples']
            self.assertEqual('Where is the payroll calendar?' in examples, shown)
        self.client.force_authenticate(self.users['super_admin'])
        self.assertEqual(self.client.patch(f"{URL}{item['id']}/", {'is_active': False}, format='json').status_code, 200)
        self.assertNotIn('HR drive', answer('Where is the payroll calendar?', 'hr').text)

    def test_validation(self):
        self.assertIn('answer_text', self.save(400, answer_text='  '))
        self.assertIn('question', self.save(400, question='???'))
        self.assertIn('lookup_question', self.save(400, answer_type='lookup', lookup_question='what is the weather'))
        self.assertIn('lookup_question', self.save(400, answer_type='lookup', lookup_question=''))
        for link in ('https://example.com', '//example.com', 'javascript:alert(1)', 'tickets'):
            self.assertIn('link_path', self.save(400, link_path=link))
        self.assertIn('alternatives', self.save(400, alternatives=['x'] * 21))
        self.assertEqual(SavedAnswer.objects.count(), 0)

    def test_repeated_wordings(self):
        item = self.save(alternatives=['connect to vpn', 'vpn setup', 'VPN setup?'])
        self.assertEqual(item['alternatives'], ['vpn setup'])
        self.assertIn('How do I connect to the VPN?', str(self.save(400, question='setup of the vpn')['question']))
        edited = self.client.patch(f"{URL}{item['id']}/", {'answer_text': 'New answer.'}, format='json')
        self.assertEqual((edited.status_code, edited.data['alternatives']), (200, ['vpn setup']))
        self.assertEqual(edited.data['updated_by_name'], 'Test super_admin')
        self.assertEqual(answer('vpn setup', 'hr').text, 'New answer.')

    def test_only_super_admins_manage_answers(self):
        item = self.save()
        for role in ('it_specialist', 'hr', 'employee'):
            self.client.force_authenticate(self.users[role])
            self.assertEqual(self.client.get(URL).status_code, 403)
            self.assertEqual(self.client.post(URL, {}, format='json').status_code, 403)
            self.assertEqual(self.client.delete(f"{URL}{item['id']}/").status_code, 403)
            self.assertEqual(self.client.post(f'{URL}try/', {'question': 'x'}, format='json').status_code, 403)
        self.assertEqual(SavedAnswer.objects.count(), 1)

    def test_try_and_delete(self):
        item = self.save(audience='it')
        for role, intent in (('it_specialist', 'saved'), ('hr', 'unknown')):
            data = self.client.post(f'{URL}try/', {'question': 'connect to vpn', 'role': role}, format='json').data
            self.assertEqual(data['intent'], intent)
        self.assertEqual(self.client.get(f'{URL}lookups/').data['lookups'], EXAMPLES)
        self.assertEqual(self.client.delete(f"{URL}{item['id']}/").status_code, 204)
        self.assertEqual(answer('connect to vpn', 'it_specialist').intent, 'unknown')
