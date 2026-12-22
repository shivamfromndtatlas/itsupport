from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.allocation.models import AssetAllocation, LicenseAllocation
from apps.employees.models import Employee
from apps.integrations.models import ShiftActivityDay, ShiftInactivityAlert
from apps.inventory.models import Asset, AssetType, SoftwareLicense
from apps.onboarding.models import NewJoinerRequest
from apps.organisations.models import Organisation, OrganisationLocation, Shift
from apps.sop.models import SOP, SOPCategory, SOPStep
from apps.tickets.models import Ticket

from .answers import EXAMPLES, answer


class MoreAnswersTests(TestCase):
    """Made-up people and devices."""

    @classmethod
    def setUpTestData(cls):
        today = cls.today = timezone.localdate()
        yesterday = today - timedelta(days=1)
        users = get_user_model().objects
        cls.admin = users.create_user(email='admin@example.com', password='x', role='super_admin', full_name='Admin User')
        cls.hr = users.create_user(email='hr@example.com', password='x', role='hr', full_name='Hr User')
        base = Organisation.objects.create(name='Base', address='a', city='Delhi', country='India', is_base=True)
        Organisation.objects.create(name='Client Co', address='a', city='Boston', country='USA')
        OrganisationLocation.objects.create(organisation=base, name='Head Office', city='Delhi')
        day = Shift.objects.create(name='Atlas Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        us = Shift.objects.create(name='US Shift', start_time_ist=time(19, 0), end_time_ist=time(4, 0))

        def person(name, **extra):
            item = Employee.objects.create(
                full_name=name, official_email=f'{name.split()[0].lower()}.{name.split()[1].lower()}@example.com', **extra)
            item.organisations.add(base)
            return item

        cls.asha = person('Asha Example', status='active', designation='Accountant', core_process_code='07FIN', shift=day,
                          date_of_joining=today - timedelta(days=5))
        cls.ravi = person('Ravi Sample', status='on_leave', core_process_code='04OPS', shift=us,
                          date_of_joining=today - timedelta(days=800))
        person('Ravi Other', status='active', core_process_code='04OPS', shift=us)
        person('Gone Person', status='inactive')

        laptop = AssetType.objects.create(name='Laptop', asset_type='hardware')
        screen = AssetType.objects.create(name='Extended Screen', asset_type='hardware')
        arm = AssetType.objects.create(name='Monitor Arm', asset_type='hardware')
        wireless = AssetType.objects.create(name='Wireless Mouse', asset_type='hardware')
        combo = AssetType.objects.create(name='Wired Keyboard + Mouse combo', asset_type='hardware')
        cls.held = Asset.objects.create(asset_id='LAPHELD1', asset_type=laptop, status='assigned', vendor='Dell')
        for index in range(2):
            Asset.objects.create(asset_id=f'LAPSTOCK{index}', asset_type=laptop, status='available', vendor='Lenovo')
        monitor = Asset.objects.create(asset_id='SCREEN01', asset_type=screen, status='assigned', vendor='Dell')
        for kind, name in ((arm, 'ARM0001'), (wireless, 'MOUSE01'), (combo, 'COMBO01')):
            Asset.objects.create(asset_id=name, asset_type=kind, status='available')

        def give(asset, employee, start, end=None):
            AssetAllocation.objects.create(asset=asset, employee=employee, assigned_by=cls.admin, assigned_date=start,
                                           recovered_date=end, status='recovered' if end else 'active')

        give(cls.held, cls.ravi, today - timedelta(days=400), today - timedelta(days=100))
        give(cls.held, cls.asha, today)
        give(monitor, cls.asha, today - timedelta(days=200))

        adobe = SoftwareLicense.objects.create(software_name='Adobe Acrobat', total_seats=5, available_seats=4)
        LicenseAllocation.objects.create(license=adobe, employee=cls.asha, assigned_by=cls.admin, assigned_date=today)
        Ticket.objects.create(ticket_id='T-1', title='Screen flickers', category='hardware', priority='high',
                              status='open', raised_by=cls.admin)
        Ticket.objects.create(ticket_id='T-2', title='Old one', category='software', priority='low',
                              status='closed', raised_by=cls.admin, resolved_at=timezone.now())
        NewJoinerRequest.objects.create(full_name='New Person', status='pending', submitted_by=cls.hr,
                                        date_of_joining=today + timedelta(days=3))
        ShiftActivityDay.objects.create(
            employee=cls.asha, date=yesterday, employee_name='Asha Example', shift_name='Atlas Day Shift',
            shift_start_ist=time(10, 30), shift_end_ist=time(19, 30), status='completed', online_minutes=500,
            offline_minutes=40, active_minutes=450, idle_minutes=50, idle_tracking=True,
        )
        noon = timezone.make_aware(datetime.combine(yesterday, time(12, 0)))
        ShiftInactivityAlert.objects.create(
            employee=cls.asha, shift_name='Atlas Day Shift', shift_start=noon, shift_end=noon + timedelta(hours=8),
            device_names='PC', reason='idle', inactive_since=noon,
        )
        sop = SOP.objects.create(
            name='Laptop Handover', category=SOPCategory.objects.create(name='IT'), created_by=cls.admin)
        SOPStep.objects.create(sop=sop, step_number=1, title='Check the device')

    def check(self, question, *expected, role='super_admin'):
        """The answer's text and items must contain every expected string."""
        result = answer(question, role)
        shown = result.text + ' | ' + ' | '.join(f"{item['label']} ({item['detail']})" for item in result.items)
        for text in expected:
            self.assertIn(text, shown, question)
        return result

    def test_people(self):
        self.check('Who is on leave?', '1 employee is on leave', 'Ravi Sample')
        self.check('who joined in the last 30 days', '1 employee joined', 'Asha Example', 'no joining date recorded')
        self.check('How many people are in finance?', '1 current employee in Finance Process', 'Asha Example')
        self.check('employees by department', 'Operations Management Process (2)', 'Finance Process (1)')
        self.check('who left', '1 employee is marked inactive', 'Gone Person')
        self.check('Tell me about Asha', 'Designation: Accountant', 'Shift: Atlas Day Shift')
        self.check("what is asha's shift", 'Atlas Day Shift')

    def test_ambiguous_names_are_asked_about(self):
        for question in ('Tell me about Ravi', 'What devices does Ravi have?', 'how long was ravi active yesterday'):
            result = self.check(question, 'More than one person', 'Ravi Sample', 'Ravi Other')
            self.assertEqual(result.intent, 'which_person')
            # The suggested questions must work when clicked.
            self.assertNotEqual(answer(result.items[0]['label'], 'hr').intent, 'which_person')

    def test_assets(self):
        self.check('Which laptops are in stock?', '2 laptops in stock', 'LAPSTOCK0')
        self.check('laptops by brand', '3 laptops by brand', 'Lenovo (2)', 'Dell (1)')
        self.check('how many lenovo laptops', 'You have 2 Lenovo laptops')
        self.check('how many dell laptops are in stock', 'There are no Dell laptops in stock')
        self.check('Tell me about LAPHELD1', 'Brand: Dell', 'Assigned to: Asha Example')
        self.check('Who had LAPHELD1 before?', 'assigned 2 times', 'Asha Example', 'Ravi Sample')
        self.check('who has no laptop?', '2 current employees have no laptop', 'Ravi Sample', 'Ravi Other')
        self.check('how many laptops were assigned this week', '1 laptop assigned this week', 'LAPHELD1')
        self.check('what was returned in the last 6 months', '1 asset returned', 'Ravi Sample')

    def test_asset_words_are_not_mixed_up(self):
        self.check('how many monitor arms do we have', 'You have 1 monitor arm in total')
        self.check('how many wireless mice are in stock', 'You have 1 wireless mouse in stock, out of 1')
        self.check('how many mice are in stock', 'You have 2 mice in stock')
        result = self.check('what laptop does asha have', '1 laptop assigned', 'LAPHELD1')
        self.assertEqual(len(result.items), 1)
        self.assertEqual(len(self.check('what devices does asha have', '2 assets assigned').items), 2)

    def test_licences_and_tickets(self):
        self.check('who has the adobe licence', 'Asha Example')
        self.check('how many adobe licences are left', '1 of 5 seats used, 4 left')
        self.check('show open tickets', '1 open ticket', 'T-1 Screen flickers', 'High')
        self.check('tickets by priority', '1 ticket by priority', 'High (1)')
        self.check('tickets raised today', '2 tickets raised today')
        self.check('unassigned hardware tickets', '1 unassigned hardware open ticket')
        self.check('how many open tickets are there', '1 open ticket')

    def test_shifts_and_activity(self):
        self.check('What are the shift timings?', 'Atlas Day Shift: 10:30 to 19:30', 'US Shift: 19:00 to 04:00')
        self.check('who works the us shift', '2 current employees on US Shift')
        self.check('when does the day shift start', 'Atlas Day Shift: 10:30')
        self.check('Who was idle yesterday?', '1 inactivity alert yesterday', 'Asha Example', 'ongoing')
        self.check('how long was asha active yesterday', '7h 30m active', '8h 20m online')
        self.check('how many hours did asha work last year', 'No shift activity is recorded' if self.today.day > 1 or self.today.month > 1 else '')

    def test_onboarding_organisations_and_overview(self):
        self.check('who is joining in the next 7 days', '1 new joiner', 'New Person')
        self.check('how many onboarding requests are pending', '1 onboarding request')
        self.check('list our clients', '1 client recorded', 'Client Co (Boston, USA)')
        self.check('what office locations do we have', 'Head Office')
        self.check('give me a summary', 'Employees: 3 current, 1 on leave', 'Tickets: 1 open')

    def test_restricted_topics_follow_the_role(self):
        restricted = {
            'what sops do we have': (('super_admin', 'it_specialist'), 'Laptop Handover'),
            'steps of the laptop handover sop': (('super_admin', 'it_specialist'), 'Check the device'),
            'how many laptops are out of warranty': (('super_admin', 'it_specialist'), 'out of warranty'),
            'who can log in to the portal': (('super_admin',), 'Admin User'),
        }
        for question, (allowed, expected) in restricted.items():
            for role in ('super_admin', 'it_specialist', 'hr', None):
                with self.subTest(question=question, role=role):
                    result = answer(question, role)
                    if role in allowed:
                        self.assertIn(expected, f'{result.text} {result.items}')
                    else:
                        self.assertIn('only available to', result.text)
                        self.assertEqual(result.items, [])

    def test_endpoint_uses_the_signed_in_role(self):
        client = APIClient()
        for user, expected in ((self.hr, 'only available to'), (self.admin, '1 active SOP')):
            client.force_authenticate(user)
            response = client.post('/api/assistant/ask/', {'question': 'what sops do we have'}, format='json')
            self.assertIn(expected, response.data['text'])

    def test_greeting_does_not_hide_a_question(self):
        self.check('hi, how many laptops are in stock', '2 laptops in stock')
        self.assertEqual(answer('hello').intent, 'help')
        self.assertEqual(answer('what is the weather like?').intent, 'unknown')

    def test_unknown_person_or_asset_is_said_plainly(self):
        for question in ('Tell me about Nobody Here', 'who had ZZZZZ99 before', 'what devices does Zed Nobody have'):
            self.assertEqual(answer(question).intent, 'not_found', question)

    def test_every_example_is_understood(self):
        for example in EXAMPLES:
            with self.subTest(example=example):
                self.assertNotIn(answer(example, 'super_admin').intent, ('unknown', 'help', 'empty'))
