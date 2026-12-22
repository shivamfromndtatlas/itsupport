"""Create and update tickets from IntelleTime notification emails.

IntelleTime sends one email per event: new ticket, assigned, status updated,
closed, SLA warning and SLA breached. Each email is applied once, identified by
its Gmail message id, so reading the mailbox again changes nothing.
"""
import email
import email.policy
import html
import imaplib
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from email.utils import getaddresses, parsedate_to_datetime

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from .models import Ticket

SENDER = 'notifications@ndtatlas.com'
SEARCH = f'from:{SENDER} subject:ITA'
FETCH_BATCH = 25
IST = dt_timezone(timedelta(hours=5, minutes=30))

SUBJECT = re.compile(
    r'^\[(?P<number>ITA-\d{8}-\d+)\]\s*'
    r'(?P<event>New ticket needs triage|Assigned to you|Status updated|Ticket closed|SLA Warning|SLA Breached)'
    r':\s*(?P<rest>.*)$',
    re.IGNORECASE | re.DOTALL,
)
# A label/value table row. Cells holding other rows are the page layout, not data.
CELL = r'<td[^>]*>((?:(?!<t[dr]\b).)*?)</td>'
ROW = re.compile(rf'<tr[^>]*>\s*{CELL}\s*{CELL}\s*</tr>', re.IGNORECASE | re.DOTALL)
NOTE = re.compile(r'Resolution Note\s*</div>\s*<div[^>]*>(.*?)</div>', re.IGNORECASE | re.DOTALL)
IST_TIME = re.compile(r'(\d{1,2} \w{3} \d{4}, \d{1,2}:\d{2} [AP]M) IST')

STATUSES = {
    'pending assignment': 'open',
    'assigned': 'open',
    'reopened': 'open',
    'acknowledged': 'in_progress',
    'in progress': 'in_progress',
    'resolved': 'resolved',
    'closed': 'closed',
}
IMPLIED_STATUS = {'new ticket needs triage': 'Pending Assignment', 'assigned to you': 'Assigned', 'ticket closed': 'Closed'}
CATEGORIES = {'it software': 'software', 'it hardware': 'hardware', 'it network': 'network'}


class TicketMailError(RuntimeError):
    """The mailbox could not be read; the message is safe to show."""


def _text(fragment):
    return html.unescape(re.sub(r'<[^>]+>', '', fragment)).strip()


def parse_email(message_id, subject, sent_at, body=''):
    """One notification as a dict, or None when the email isn't about a ticket."""
    match = SUBJECT.match(' '.join(subject.split()))
    if not match:
        return None
    event = match['event'].lower()
    fields = {_text(label).lower(): _text(value) for label, value in ROW.findall(body)}
    status = fields.get('new status') or fields.get('status') or IMPLIED_STATUS.get(event, '')
    if event == 'status updated' and not status:
        status = match['rest'].strip()
    due = IST_TIME.search(fields.get('resolution due', ''))
    note = NOTE.search(body)
    return {
        'id': message_id,
        'number': match['number'].upper(),
        'event': match['event'],
        'at': sent_at,
        'title': fields.get('subject') or ('' if event == 'status updated' else match['rest'].strip()),
        'status': status,
        'category': fields.get('category', ''),
        'priority': fields.get('priority', '').lower(),
        'requester': fields.get('requester', ''),
        'assigned_to': fields.get('assigned to', ''),
        'due_at': datetime.strptime(due[1], '%d %b %Y, %I:%M %p').replace(tzinfo=IST) if due else None,
        'note': _text(note[1]) if note else '',
        'breached': event == 'sla breached',
    }


def _only(queryset):
    found = list(queryset[:2])
    return found[0] if len(found) == 1 else None


def _find_employee(name):
    from apps.employees.models import Employee

    return _only(Employee.objects.filter(Q(alias_name__iexact=name) | Q(full_name__iexact=name))) if name else None


def _find_user(name):
    from apps.users.models import User

    return _only(User.objects.filter(full_name__iexact=name, is_active=True)) if name else None


def _find_assignee(name):
    """Portal accounts may hold just a first name ("Pat" for "Pat Sample")."""
    return _find_user(name) or (_find_user(name.split()[0]) if name else None)


def _fallback_owner():
    """raised_by must be a portal user, but requesters usually have no portal account."""
    from apps.users.models import User

    user = User.objects.filter(role='super_admin', is_active=True).order_by('id').first()
    if user is None:
        raise TicketMailError('Create an active super admin before importing tickets.')
    return user


def _apply(item):
    """Apply one email. Returns 'created', 'updated' or 'skipped'."""
    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().filter(ticket_id=item['number']).first()
        created = ticket is None
        if created:
            ticket = Ticket(
                ticket_id=item['number'],
                source='intelletime',
                title=item['title'] or item['number'],
                description='Imported from an IntelleTime email. The full description is in IntelleTime.',
                raised_by=_find_user(item['requester']) or _fallback_owner(),
            )
        elif any(entry['id'] == item['id'] for entry in ticket.email_history):
            return 'skipped'

        ticket.email_history = sorted(
            ticket.email_history
            + [{'id': item['id'], 'at': item['at'].isoformat(), 'event': item['event'], 'status': item['status']}],
            key=lambda entry: datetime.fromisoformat(entry['at']),
        )
        newest = ticket.last_email_at is None or item['at'] > ticket.last_email_at

        # Details: the newest email wins; an older one only fills gaps.
        def put(field, value):
            if value and (newest or not getattr(ticket, field)):
                setattr(ticket, field, value)

        if item['title'] and (newest or ticket.title == ticket.ticket_id):
            ticket.title = item['title'][:300]
        put('source_category', item['category'])
        put('requester_name', item['requester'])
        put('due_at', item['due_at'])
        put('resolution_note', item['note'])
        put('assigned_to', _find_assignee(item['assigned_to']))
        if ticket.employee is None:
            ticket.employee = _find_employee(item['requester'])
        if item['priority'] in dict(Ticket.PRIORITY_CHOICES) and (newest or created):
            ticket.priority = item['priority']
        if item['category'].lower() in CATEGORIES and (newest or created):
            ticket.category = CATEGORIES[item['category'].lower()]
        ticket.sla_breached = ticket.sla_breached or item['breached']

        if newest:
            ticket.last_email_at = item['at']
            if item['status']:
                ticket.source_status = item['status']
                status = STATUSES.get(item['status'].lower(), ticket.status)
                if status in ('open', 'in_progress'):
                    ticket.resolved_at = None
                elif ticket.resolved_at is None:
                    ticket.resolved_at = item['at']
                ticket.status = status
        ticket.save()
        # created_at is set by the database layer; the real date is the first email's.
        Ticket.objects.filter(pk=ticket.pk).update(
            created_at=datetime.fromisoformat(ticket.email_history[0]['at'])
        )
        return 'created' if created else 'updated'


def import_emails(items):
    """Apply parsed emails oldest first. Returns how many tickets were created and updated."""
    created, updated = set(), set()
    for item in sorted((item for item in items if item), key=lambda item: item['at']):
        result = _apply(item)
        if result == 'created':
            created.add(item['number'])
        elif result == 'updated':
            updated.add(item['number'])
    return {'created': len(created), 'updated': len(updated - created)}


def known_ids():
    histories = Ticket.objects.filter(source='intelletime').values_list('email_history', flat=True)
    return {entry['id'] for history in histories for entry in history}


def is_configured():
    return bool(settings.TICKET_MAIL_USER and settings.TICKET_MAIL_APP_PASSWORD)


def _all_mail(connection):
    """Gmail names this folder in the account's language, so find it by its flag."""
    for line in connection.list()[1]:
        if line and rb'\All' in line:
            return line.decode().rsplit(' "/" ', 1)[-1]
    return 'INBOX'


def fetch_new(skip):
    """Unseen-by-us ticket emails, read without marking them as read."""
    try:
        connection = imaplib.IMAP4_SSL(settings.TICKET_MAIL_HOST, timeout=20)
    except OSError as exc:
        raise TicketMailError('Could not reach the mail server.') from exc
    try:
        try:
            connection.login(settings.TICKET_MAIL_USER, settings.TICKET_MAIL_APP_PASSWORD)
        except imaplib.IMAP4.error as exc:
            raise TicketMailError(
                'Google refused the mailbox sign-in. Check TICKET_MAIL_USER and TICKET_MAIL_APP_PASSWORD in .env.'
            ) from exc
        connection.select(_all_mail(connection), readonly=True)
        uids = connection.uid('SEARCH', 'X-GM-RAW', f'"{SEARCH}"')[1][0].split()
        wanted = {}
        for start in range(0, len(uids), 200):
            for line in connection.uid('FETCH', b','.join(uids[start:start + 200]), '(X-GM-MSGID)')[1]:
                found = re.search(rb'X-GM-MSGID (\d+).*?UID (\d+)|UID (\d+).*?X-GM-MSGID (\d+)', line or b'')
                if found:
                    gmail_id, uid = (found[1], found[2]) if found[1] else (found[4], found[3])
                    message_id = f'{int(gmail_id):x}'
                    if message_id not in skip:
                        wanted[uid] = message_id
        items, remaining = [], list(wanted)
        for start in range(0, len(remaining), FETCH_BATCH):
            for part in connection.uid('FETCH', b','.join(remaining[start:start + FETCH_BATCH]), '(UID BODY.PEEK[])')[1]:
                if isinstance(part, tuple):
                    uid = re.search(rb'UID (\d+)', part[0])[1]
                    items.append(parse_message(wanted[uid], part[1]))
        return items
    except (imaplib.IMAP4.error, OSError) as exc:
        raise TicketMailError('The mail server stopped responding. Try again in a moment.') from exc
    finally:
        try:
            connection.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


def parse_message(message_id, raw):
    message = email.message_from_bytes(raw, policy=email.policy.default)
    if [address.lower() for _, address in getaddresses([str(message['From'] or '')])] != [SENDER]:
        return None
    body = message.get_body(preferencelist=('html',))
    return parse_email(
        message_id,
        str(message['Subject'] or ''),
        parsedate_to_datetime(str(message['Date'])),
        body.get_content() if body else '',
    )


def sync():
    if not is_configured():
        raise TicketMailError('Ticket email is not set up. Add TICKET_MAIL_USER and TICKET_MAIL_APP_PASSWORD to .env.')
    return import_emails(fetch_new(known_ids()))
