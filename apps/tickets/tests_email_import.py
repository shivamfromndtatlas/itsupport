from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.tickets.email_import import SENDER, TicketMailError, fetch_new, import_emails, known_ids, parse_message
from apps.tickets.models import Ticket

START = datetime(2030, 1, 7, 9, 0, tzinfo=timezone.utc)


def body(note='', **fields):
    rows = ''.join(
        f'<tr>\r\n <td style="x">{label.replace("_", " ")}</td>\r\n <td><strong> {value} </strong></td>\r\n</tr>'
        for label, value in fields.items()
    )
    note = f'<div>Resolution Note</div>\r\n<div style="y">\r\n {note}\r\n</div>' if note else ''
    return f'<table><tr><td><table><tr><td>Title</td></tr><tr><td><table>{rows}</table>{note}</td></tr></table></td></tr></table>'


def raw(subject, minutes=0, html='', sender=SENDER, to='it@example.com'):
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = f'IntelleTime <{sender}>', to, subject
    message['Date'] = START + timedelta(minutes=minutes)
    message.set_content(subject)
    message.add_alternative(html, subtype='html')
    return message.as_bytes()


NEW = raw(
    '[ITA-20300107-0001] New ticket needs triage: Can&#39;t print'.replace('&#39;', "'"),
    html=body(Ticket_Number='ITA-20300107-0001', Subject='Can&#39;t print', Category='IT Support', Priority='Critical',
              Status='Pending Assignment', Requester='Pat Sample',
              Resolution_Due='07 Jan 2030, 06:54 PM EST / 08 Jan 2030, 05:24 AM IST'),
)
ASSIGNED = raw(
    "[ITA-20300107-0001] Assigned to you: Can't print", 10,
    body(Subject='Can&#39;t print', Priority='High', Status='Assigned', Requester='Pat Sample', Assigned_To='IT Person'),
)
RESOLVED = raw(
    '[ITA-20300107-0001] Status updated: Resolved', 20,
    body(note='Cable &amp; driver replaced', Previous_Status='In Progress', New_Status='Resolved', Requester='Pat Sample'),
    to='pat@example.com',
)
CLOSED = raw("[ITA-20300107-0001] Ticket closed: Can't print", 30, body(Requester='Pat Sample'))


class TicketEmailImportTests(TestCase):
    def setUp(self):
        cache.clear()
        create = get_user_model().objects.create_user
        self.admin = create(email='a@example.com', password='x', full_name='Admin', role='super_admin')
        self.it = create(email='it@example.com', password='x', full_name='IT Person', role='it_specialist')
        self.hr = create(email='hr@example.com', password='x', full_name='HR', role='hr')

    def load(self, **messages):
        return import_emails(parse_message(key, value) for key, value in messages.items())

    def ticket(self):
        return Ticket.objects.get(ticket_id='ITA-20300107-0001')

    def test_new_ticket(self):
        self.assertEqual(self.load(a=NEW), {'created': 1, 'updated': 0})
        ticket = self.ticket()
        self.assertEqual((ticket.title, ticket.priority, ticket.status), ("Can't print", 'critical', 'open'))
        self.assertEqual((ticket.requester_name, ticket.source_status), ('Pat Sample', 'Pending Assignment'))
        self.assertEqual(ticket.due_at, datetime(2030, 1, 7, 23, 54, tzinfo=timezone.utc))
        self.assertEqual(ticket.created_at, START)
        self.assertIsNone(ticket.assigned_to)

    def test_whole_life_in_any_order(self):
        self.load(d=CLOSED, b=ASSIGNED, c=RESOLVED, a=NEW)
        ticket = self.ticket()
        self.assertEqual((ticket.status, ticket.source_status, ticket.priority), ('closed', 'Closed', 'high'))
        self.assertEqual(ticket.assigned_to, self.it)
        self.assertEqual(ticket.resolution_note, 'Cable & driver replaced')
        self.assertEqual(ticket.resolved_at, START + timedelta(minutes=20))
        self.assertEqual([entry['id'] for entry in ticket.email_history], ['a', 'b', 'c', 'd'])

    def test_older_email_fills_gaps_but_keeps_status(self):
        self.load(d=CLOSED)
        self.assertEqual(self.load(a=NEW), {'created': 0, 'updated': 1})
        ticket = self.ticket()
        self.assertEqual(ticket.status, 'closed')
        self.assertIsNotNone(ticket.due_at)
        self.assertEqual(ticket.created_at, START)

    def test_same_email_is_applied_once(self):
        self.load(a=NEW)
        self.assertEqual(self.load(a=NEW), {'created': 0, 'updated': 0})
        self.assertEqual(known_ids(), {'a'})

    def test_other_senders_and_subjects_are_ignored(self):
        fake = raw('[ITA-20300107-0009] New ticket needs triage: x', sender='someone@example.org')
        late = raw('IntelleTime - Late Clock-In Alert - Someone')
        self.assertEqual(self.load(a=fake, b=late), {'created': 0, 'updated': 0})

    def test_assignee_matches_a_first_name_only_account(self):
        self.it.full_name = 'IT'
        self.it.save()
        self.load(a=ASSIGNED)
        self.assertEqual(self.ticket().assigned_to, self.it)

    def test_sla_breach_is_flagged(self):
        self.load(a=NEW, b=raw("[ITA-20300107-0001] SLA Breached: Can't print", 5, body(Status='In Progress')))
        self.assertTrue(self.ticket().sla_breached)
        self.assertEqual(self.ticket().status, 'in_progress')

    def test_employee_is_matched_by_alias(self):
        from apps.employees.models import Employee

        employee = Employee.objects.create(employee_id='E1', full_name='Real Name', alias_name='Pat Sample',
                                           official_email='pat@example.com')
        self.load(a=NEW)
        self.assertEqual(self.ticket().employee, employee)

    def test_portal_status_change_replaces_the_email_label(self):
        self.load(a=NEW)
        client = APIClient()
        client.force_authenticate(self.it)
        data = client.patch(f'/api/tickets/{self.ticket().pk}/', {'status': 'resolved'}, format='json').data
        self.assertEqual((data['status'], data['source_status'], data['raised_by_name']), ('resolved', '', 'Pat Sample'))

    @override_settings(TICKET_MAIL_USER='', TICKET_MAIL_APP_PASSWORD='')
    def test_endpoint_roles_and_missing_setup(self):
        client = APIClient()
        client.force_authenticate(self.hr)
        self.assertEqual(client.post('/api/tickets/sync-email/').status_code, 403)
        client.force_authenticate(self.it)
        self.assertEqual(client.post('/api/tickets/sync-email/').status_code, 502)
        self.assertEqual(client.post('/api/tickets/sync-email/', {'auto': True}, format='json').status_code, 200)

    @override_settings(TICKET_MAIL_USER='it@example.com', TICKET_MAIL_APP_PASSWORD='made-up')
    def test_mailbox_is_read_only_and_known_emails_are_not_downloaded(self):
        with patch('apps.tickets.email_import.imaplib.IMAP4_SSL') as server:
            box = server.return_value
            box.list.return_value = ('OK', [rb'(\HasNoChildren) "/" "INBOX"', rb'(\All \HasNoChildren) "/" "[Gmail]/All Mail"'])
            box.uid.side_effect = [
                ('OK', [b'7 8']),
                ('OK', [b'1 (X-GM-MSGID 255 UID 7)', b'2 (X-GM-MSGID 256 UID 8)']),
                ('OK', [(b'2 (UID 8 BODY[] {9}', NEW), b')']),
            ]
            items = fetch_new({'ff'})
        box.select.assert_called_once_with('"[Gmail]/All Mail"', readonly=True)
        self.assertEqual([item['id'] for item in items], ['100'])
        self.assertEqual(box.uid.call_args.args[1:], (b'8', '(UID BODY.PEEK[])'))

    @override_settings(TICKET_MAIL_USER='it@example.com', TICKET_MAIL_APP_PASSWORD='made-up')
    def test_unreachable_mail_server(self):
        with patch('apps.tickets.email_import.imaplib.IMAP4_SSL', side_effect=OSError):
            with self.assertRaises(TicketMailError):
                fetch_new(set())
