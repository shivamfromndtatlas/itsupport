from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.tickets.models import Ticket, TicketComment


class TicketTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.employee = User.objects.create_user(
            email='emp@example.com', password='pass1234', full_name='Emp', role='employee',
        )
        self.it = User.objects.create_user(
            email='it@example.com', password='pass1234', full_name='IT Person', role='it_specialist',
        )
        self.emp_client = APIClient()
        self.emp_client.force_authenticate(user=self.employee)
        self.it_client = APIClient()
        self.it_client.force_authenticate(user=self.it)

    def raise_ticket(self, **extra):
        payload = {'title': 'Laptop broken', 'description': 'Screen flickers', 'category': 'hardware', **extra}
        return self.emp_client.post('/api/tickets/', payload, format='json')

    def test_ticket_ids_stay_unique_after_a_delete(self):
        first = Ticket.objects.create(title='a', description='a', raised_by=self.employee)
        second = Ticket.objects.create(title='b', description='b', raised_by=self.employee)
        first.delete()

        third = Ticket.objects.create(title='c', description='c', raised_by=self.employee)

        self.assertNotEqual(third.ticket_id, second.ticket_id)
        self.assertTrue(third.ticket_id.endswith('-0003'))

    def test_employee_cannot_triage_or_delete_their_ticket(self):
        ticket_id = self.raise_ticket(status='closed', assigned_to=self.employee.id).data['id']
        ticket = Ticket.objects.get(pk=ticket_id)
        self.assertEqual(ticket.status, 'open')
        self.assertIsNone(ticket.assigned_to)

        url = f'/api/tickets/{ticket_id}/'
        self.assertEqual(self.emp_client.patch(url, {'status': 'closed'}, format='json').status_code, 403)
        self.assertEqual(self.emp_client.delete(url).status_code, 403)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'open')

    def test_staff_resolving_through_patch_sets_resolved_at(self):
        ticket_id = self.raise_ticket().data['id']

        response = self.it_client.patch(f'/api/tickets/{ticket_id}/', {'status': 'resolved'}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(Ticket.objects.get(pk=ticket_id).resolved_at)

    def test_comment_posts_through_the_ticket_and_shows_its_author(self):
        ticket_id = self.raise_ticket().data['id']

        response = self.emp_client.post(f'/api/tickets/{ticket_id}/comments/', {'comment': 'Any update?'}, format='json')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['commented_by_name'], 'Emp')
        self.assertEqual(response.data['ticket'], ticket_id)

    def test_comment_cannot_be_moved_to_another_ticket(self):
        mine = self.raise_ticket().data['id']
        other = Ticket.objects.create(title='x', description='x', raised_by=self.it)
        comment = TicketComment.objects.create(ticket_id=mine, commented_by=self.employee, comment='hi')

        self.emp_client.patch(f'/api/tickets/comments/{comment.id}/', {'ticket': other.id}, format='json')

        comment.refresh_from_db()
        self.assertEqual(comment.ticket_id, mine)

    def test_deleting_a_user_with_tickets_is_refused(self):
        self.raise_ticket()
        admin = get_user_model().objects.create_user(
            email='admin@example.com', password='pass1234', full_name='Admin', role='super_admin',
        )
        client = APIClient()
        client.force_authenticate(user=admin)

        response = client.delete(f'/api/auth/users/{self.employee.id}/')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(Ticket.objects.filter(raised_by=self.employee).count(), 1)

    def test_only_staff_can_assign_resolve_or_close(self):
        ticket_id = self.raise_ticket().data['id']
        for action in ('assign', 'resolve', 'close'):
            url = f'/api/tickets/{ticket_id}/{action}/'
            payload = {'assigned_to': self.it.id}
            with self.subTest(action=action):
                self.assertEqual(self.emp_client.post(url, payload, format='json').status_code, 403)
                self.assertEqual(self.it_client.post(url, payload, format='json').status_code, 200)
