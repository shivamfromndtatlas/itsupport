"""
More question types for the offline portal assistant (see answers.py).

These run before the handlers in answers.py, so each must return None unless the
question is clearly its own. A handler gets the normalised question and the
user's role.

  * people        - "who is on leave?", "tell me about Asha Rao", "who joined this month?",
                    "how many people are in finance?", "who works the US shift?"
  * assets        - "which laptops are in stock?", "laptops by brand", "how many Lenovo laptops?",
                    "tell me about LAP1234", "who had LAP1234 before?", "who has no laptop?",
                    "what was assigned this week?"
  * licences      - "who has the Adobe licence?"
  * tickets       - "show open tickets", "tickets by priority", "tickets raised this week"
  * onboarding    - "who is joining next month?"
  * shifts        - "what are the shift timings?", "who was idle yesterday?",
                    "how long was Asha active yesterday?"
  * organisations - "list our clients", "what office locations do we have?"
  * SOPs          - "what SOPs do we have?", "steps of the onboarding SOP" (IT and super admins)
  * portal users  - "who can sign in to the portal?" (super admins)
  * overview      - "give me a summary"
"""
import re
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from .answers import (
    MAX_LIST,
    Answer,
    _asset_types_for,
    _find_asset,
    _plural,
    _status_in,
    _type_label,
)

IT_ROLES = ('it_specialist', 'super_admin')

# Words that name a department -> core process code.
DEPARTMENTS = [
    (r'\baeis\b', '01AOS'),
    (r'\b(business development|bd|sales)\b', '02BDP'),
    (r'\b(hr|human resources?|peoples? process)\b', '03HRP'),
    (r'\b(operations?|ops)\b', '04OPS'),
    (r'\b(quality|qa|compliance)\b', '05QCP'),
    (r'\b(technology|tech|it (team|department|process|staff|people|employees))\b', '06TMP'),
    (r'\b(finance|accounts|accounting)\b', '07FIN'),
    (r'\b(training)\b', '08TRD'),
    (r'\b(innovation)\b', '09ILP'),
]

PEOPLE = r'\b(who|employee|employees|staff|people|person|anyone|anybody|everyone|team members?)\b'
LISTING = r'\b(which|list|show|what|name|names|give me|see)\b'
COUNTING = r'\b(how many|number of|count|total)\b'
OTHER_TOPICS = r'\b(warrant\w*|license\w*|seats?|tickets?|sops?)\b'


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _day(value):
    return value.strftime('%d %b %Y') if value else 'unknown'


def _listed(count):
    return f' Showing the first {MAX_LIST}.' if count > MAX_LIST else ''


def _period(text):
    """(first day, last day, label) for the period the question names, or None."""
    today = timezone.localdate()
    monday = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    match = re.search(r'\b(last|past|previous|next|coming)\s+(\d{1,3})\s+(day|week|month)s?\b', text)
    if match:
        count = int(match.group(2))
        days = count * {'day': 1, 'week': 7, 'month': 30}[match.group(3)]
        ahead = match.group(1) in ('next', 'coming')
        label = f'in the {"next" if ahead else "last"} {_plural(count, match.group(3))}'
        return (today, today + timedelta(days=days), label) if ahead else (today - timedelta(days=days), today, label)
    fixed = [
        (r'\btoday\b', today, today, 'today'),
        (r'\byesterday\b', today - timedelta(days=1), today - timedelta(days=1), 'yesterday'),
        (r'\btomorrow\b', today + timedelta(days=1), today + timedelta(days=1), 'tomorrow'),
        (r'\bthis week\b', monday, monday + timedelta(days=6), 'this week'),
        (r'\blast week\b', monday - timedelta(days=7), monday - timedelta(days=1), 'last week'),
        (r'\bnext week\b', monday + timedelta(days=7), monday + timedelta(days=13), 'next week'),
        (r'\bthis month\b', month, next_month - timedelta(days=1), 'this month'),
        (r'\blast month\b', (month - timedelta(days=1)).replace(day=1), month - timedelta(days=1), 'last month'),
        (r'\bnext month\b', next_month, (next_month + timedelta(days=32)).replace(day=1) - timedelta(days=1), 'next month'),
        (r'\bthis year\b', today.replace(month=1, day=1), today.replace(month=12, day=31), 'this year'),
        (r'\blast year\b', today.replace(year=today.year - 1, month=1, day=1),
         today.replace(year=today.year - 1, month=12, day=31), 'last year'),
    ]
    for pattern, start, end, label in fixed:
        if re.search(pattern, text):
            return start, end, label
    return None


def people_named(text):
    """The employees whose name best matches the question; several when it is ambiguous."""
    from apps.employees.models import Employee

    words = {word for word in re.findall(r'[a-z]+', text) if len(word) > 2}
    best, best_score = [], 0
    for person in Employee.objects.select_related('shift', 'line_manager'):
        # The better of the real name and the alias, so a shared first name isn't counted twice.
        score = max(
            len(words & {part for part in re.findall(r'[a-z]+', str(name or '').lower()) if len(part) > 2})
            for name in (person.full_name, person.alias_name)
        )
        if person.employee_id and re.search(rf'(?<!\w){re.escape(person.employee_id.lower())}(?!\w)', text):
            score += 5
        if score > best_score:
            best, best_score = [person], score
        elif score and score == best_score:
            best.append(person)
    return best


def which_person(people, question):
    return Answer(
        'More than one person matches. Which one do you mean?',
        items=[{'label': question.format(name=person.full_name), 'detail': '', 'link': ''} for person in people[:MAX_LIST]],
        intent='which_person',
    )


def _own_people(**filters):
    """Current employees of this company (not clients)."""
    from apps.employees.models import Employee

    return (
        Employee.objects.filter(organisations__is_base=True, status__in=('active', 'on_leave'), **filters)
        .distinct().order_by('full_name')
    )


def _person_item(person, detail=''):
    return {'label': person.full_name, 'detail': detail or person.designation, 'link': f'/employees/{person.pk}'}


def _asset_item(asset, detail=''):
    return {'label': f'{asset.asset_type.name} {asset.asset_id}', 'detail': detail,
            'link': f'/inventory/assets/{asset.pk}'}


def _breakdown(values):
    """Count items, largest first."""
    counts = Counter(value or 'Not recorded' for value in values)
    return [{'label': str(key), 'detail': str(count), 'link': ''} for key, count in counts.most_common(MAX_LIST)]


def _attributes(asset, names):
    from apps.inventory.warranty import _named_attributes

    attrs = _named_attributes(asset, names)
    return {**attrs, 'Brand': attrs.get('Brand') or asset.vendor or ''}


def _only_for(who, intent):
    return Answer(f'That information is only available to {who}.', intent=intent)


# ---------------------------------------------------------------------------
# Overview, organisations, portal users, SOPs
# ---------------------------------------------------------------------------

def answer_overview(text, role):
    if not re.search(r'\b(summary|overview|snapshot)\b', text):
        return None
    from apps.inventory.models import Asset
    from apps.onboarding.models import NewJoinerRequest
    from apps.tickets.models import Ticket

    lines = [
        f'- Employees: {_own_people().count()} current, {_own_people(status="on_leave").count()} on leave',
        f'- Assets: {Asset.objects.count()} in total, {Asset.objects.filter(status="available").count()} in stock, '
        f'{Asset.objects.filter(status="assigned").count()} assigned, '
        f'{Asset.objects.filter(status="maintenance").count()} under maintenance',
        f'- Tickets: {Ticket.objects.filter(status="open").count()} open, '
        f'{Ticket.objects.filter(status="in_progress").count()} in progress',
        f'- Onboarding: {NewJoinerRequest.objects.filter(status="pending").count()} waiting for confirmation',
    ]
    return Answer('Here is where things stand:\n' + '\n'.join(lines), intent='overview')


def answer_organisations(text, role):
    from apps.organisations.models import Organisation, OrganisationLocation

    if re.search(r'\b(locations?|offices?|branch(es)?|sites?)\b', text) \
            and re.search(rf'{LISTING}|{COUNTING}|\b(where are)\b', text) and _asset_types_for(text)[0] is None \
            and not re.search(r'\b(assets?|devices?|websites?|microsoft)\b', text):
        places = OrganisationLocation.objects.select_related('organisation').order_by('organisation__name', 'name')
        return Answer(
            f'{_plural(len(places), "location is", "locations are")} recorded:' if places else 'No locations are recorded.',
            items=[{'label': place.name, 'detail': ', '.join(filter(None, [place.city, place.organisation.name])),
                    'link': ''} for place in places[:MAX_LIST]],
            intent='locations',
        )
    if re.search(r'\b(clients?|organi[sz]ations?|compan(y|ies))\b', text) and re.search(rf'{LISTING}|{COUNTING}|\bwho are\b', text) \
            and not re.search(r'\b(employees?|staff|people|assets?|laptops?|devices?)\b', text):
        only_clients = bool(re.search(r'\bclients?\b', text))
        rows = Organisation.objects.order_by('name')
        if only_clients:
            rows = rows.filter(is_base=False)
        noun = 'client' if only_clients else 'organisation'
        return Answer(
            f'{_plural(len(rows), noun)} recorded:' if rows else f'No {noun}s are recorded.',
            items=[{'label': row.name, 'detail': ', '.join(filter(None, [row.city, row.country])), 'link': ''}
                   for row in rows[:MAX_LIST]],
            intent='organisations',
        )
    return None


def answer_portal_users(text, role):
    if not re.search(r'\b(portal (users?|accounts?|admins?)|(can|has access to) .*\b(sign in|log ?in|portal)|'
                     r'super ?admins?|who has access to (this|the) portal)\b', text):
        return None
    if role != 'super_admin':
        return _only_for('super admins', 'portal_users')
    from apps.users.models import User

    users = User.objects.filter(is_active=True).order_by('full_name')
    if re.search(r'\bsuper ?admins?\b', text):
        users = users.filter(role='super_admin')
    return Answer(
        f'{_plural(len(users), "active portal account")}:',
        items=[{
            'label': user.full_name or user.email,
            'detail': f'{user.get_role_display()} · last sign-in '
                      f'{_day(timezone.localtime(user.last_login)) if user.last_login else "not recorded"}',
            'link': '/users',
        } for user in users[:MAX_LIST]],
        intent='portal_users',
    )


def answer_sops(text, role):
    if not re.search(r'\b(sops?|procedures?)\b', text):
        return None
    if role not in IT_ROLES:
        return _only_for('IT and super admins', 'sops')
    from apps.sop.models import SOP

    sops = list(SOP.objects.filter(is_active=True).prefetch_related('steps').order_by('name'))
    if not sops:
        return Answer('No SOPs are recorded in the portal yet.', intent='sops')
    named = [
        sop for sop in sops
        if any(re.search(rf'\b{re.escape(word)}\b', text) for word in re.findall(r'[a-z]{4,}', sop.name.lower())
               if word not in ('procedure', 'process', 'steps'))
    ]
    if len(named) == 1:
        steps = sorted(named[0].steps.all(), key=lambda step: step.step_number)
        lines = '\n'.join(f'{step.step_number}. {step.title}' for step in steps)
        return Answer(
            f'{named[0].name} has {_plural(len(steps), "step")}' + (f':\n{lines}' if lines else '.'),
            items=[{'label': 'SOP Management', 'detail': 'Open page', 'link': '/sop'}], intent='sops',
        )
    return Answer(
        f'{_plural(len(sops), "active SOP")}:',
        items=[{'label': sop.name, 'detail': _plural(len(sop.steps.all()), 'step'), 'link': '/sop'}
               for sop in (named or sops)[:MAX_LIST]],
        intent='sops',
    )


# ---------------------------------------------------------------------------
# Tickets, licences, onboarding
# ---------------------------------------------------------------------------

def answer_ticket_list(text, role):
    if not re.search(r'\btickets?\b', text):
        return None
    from apps.tickets.models import Ticket

    tickets = Ticket.objects.select_related('assigned_to').order_by('-created_at')
    for field in ('priority', 'category', 'status'):
        if re.search(rf'\b(by|per|each) {field}\b', text):
            if not re.search(r'\ball\b', text) and field != 'status':
                tickets = tickets.filter(status__in=('open', 'in_progress'))
            rows = [getattr(ticket, f'get_{field}_display')() for ticket in tickets]
            if not rows:
                return Answer('There are no tickets to break down.', intent='ticket_list')
            return Answer(f'{_plural(len(rows), "ticket")} by {field}:', items=_breakdown(rows), intent='ticket_list')

    period = _period(text)
    unassigned = re.search(r'\b(unassigned|not assigned|nobody|no one)\b', text)
    category = next((key for key in ('hardware', 'software', 'network', 'access')
                     if re.search(rf'\b{key}\b', text)), None)
    if not (period or unassigned or category or re.search(LISTING, text) or re.search(r'\b(oldest|latest|newest|recent)\b', text)):
        return None

    label = 'ticket'
    if re.search(r'\b(resolved|closed|done)\b', text):
        tickets, label = tickets.filter(status__in=('resolved', 'closed')), 'resolved or closed ticket'
        date_field = 'resolved_at'
    else:
        date_field = 'created_at'
        if not period or re.search(r'\b(open|pending)\b', text):
            tickets, label = tickets.filter(status__in=('open', 'in_progress')), 'open ticket'
    for priority in ('critical', 'high', 'medium', 'low'):
        if re.search(rf'\b{priority}\b', text):
            tickets, label = tickets.filter(priority=priority), f'{priority} priority {label}'
            break
    if category:
        tickets, label = tickets.filter(category=category), f'{category} {label}'
    if unassigned:
        tickets, label = tickets.filter(assigned_to__isnull=True), f'unassigned {label}'
    when = ''
    if period:
        start, end, when = period
        tickets = tickets.filter(**{f'{date_field}__date__gte': start, f'{date_field}__date__lte': end})
        when = f' {"resolved" if date_field == "resolved_at" else "raised"} {when}'
    if re.search(r'\boldest\b', text):
        tickets = tickets.order_by('created_at')
    count = tickets.count()
    if not count:
        return Answer(f'There are no {label}s{when}.', intent='ticket_list')
    return Answer(
        f'{_plural(count, label)}{when}:{_listed(count)}',
        items=[{
            'label': f'{ticket.ticket_id} {ticket.title}',
            'detail': f'{ticket.get_priority_display()} · {ticket.get_status_display()} · '
                      f'{ticket.assigned_to.full_name if ticket.assigned_to else "unassigned"}',
            'link': '/tickets',
        } for ticket in tickets[:MAX_LIST]],
        intent='ticket_list',
    )


def answer_license_holders(text, role):
    if not re.search(r'\b(who|which (employees?|people|staff)|assigned to)\b', text) or re.search(COUNTING, text):
        return None
    from apps.allocation.models import LicenseAllocation
    from apps.inventory.device_seats import license_source
    from apps.inventory.models import SoftwareLicense

    generic = ('license', 'software', 'edition', 'plan', 'the', 'and', 'for', 'pro', 'standard', 'free')
    named = [
        item for item in SoftwareLicense.objects.all()
        if any(re.search(rf'\b{re.escape(word)}\b', text)
               for word in re.findall(r'[a-z0-9]{3,}', item.software_name.lower().replace('licence', 'license'))
               if word not in generic)
    ]
    if not named:
        return None
    held = list(
        LicenseAllocation.objects.filter(license__in=named, status='active')
        .select_related('license', 'employee', 'asset').order_by('license__software_name')
    )
    names = ', '.join(item.software_name for item in named)
    if not held:
        extra = ' Its seats are counted from the devices it runs on.' if any(license_source(item) for item in named) else ''
        return Answer(f'Nobody has {names} assigned to them in the portal.{extra}', intent='license_holders')
    return Answer(
        f'{names} is assigned to:{_listed(len(held))}',
        items=[{
            'label': item.employee.full_name if item.employee else f'Asset {item.asset.asset_id}' if item.asset else 'Unknown',
            'detail': f'{item.license.software_name} · since {_day(item.assigned_date)}',
            'link': f'/employees/{item.employee_id}' if item.employee_id
                    else f'/inventory/assets/{item.asset_id}' if item.asset_id else '',
        } for item in held[:MAX_LIST]],
        intent='license_holders',
    )


def answer_upcoming_joiners(text, role):
    period = _period(text)
    if not re.search(r'\b(joining|joiners?|new hires?|join)\b', text) or re.search(r'\b(joined|joining date)\b', text):
        return None
    if not period and not re.search(r'\b(who|upcoming|soon)\b', text):
        return None
    from apps.onboarding.models import NewJoinerRequest

    today = timezone.localdate()
    start, end, label = period or (today, today + timedelta(days=90), 'in the next 90 days')
    joiners = list(
        NewJoinerRequest.objects.exclude(status='rejected')
        .filter(date_of_joining__gte=start, date_of_joining__lte=end).order_by('date_of_joining')
    )
    if not joiners:
        return Answer(f'No onboarding request has a joining date {label}.', intent='upcoming_joiners')
    return Answer(
        f'{_plural(len(joiners), "new joiner")} {label}:{_listed(len(joiners))}',
        items=[{'label': item.full_name, 'detail': ' · '.join(filter(None, [
            item.designation, _day(item.date_of_joining), item.get_status_display()])), 'link': '/onboarding'}
            for item in joiners[:MAX_LIST]],
        intent='upcoming_joiners',
    )


# ---------------------------------------------------------------------------
# Shifts and activity
# ---------------------------------------------------------------------------

def _hours(minutes):
    hours, left = divmod(round(minutes or 0), 60)
    return f'{hours}h {left:02d}m'


def answer_person_activity(text, role):
    if not re.search(r'\b(active|activity|worked?|working|online|idle|inactive|hours)\b', text) \
            or re.search(r'\b(laptops?|devices?|assets?)\b', text):
        return None
    period = _period(text)
    if not period and not re.search(r'\b(hours|how long|activity|idle)\b', text):
        return None
    people = people_named(text)
    if not people:
        return None
    if len(people) > 1:
        return which_person(people, 'How long was {name} active ' + (period[2] if period else 'yesterday') + '?')
    from apps.integrations.models import ShiftActivityDay

    person = people[0]
    yesterday = timezone.localdate() - timedelta(days=1)
    start, end, label = period or (yesterday, yesterday, 'yesterday')
    days = list(ShiftActivityDay.objects.filter(employee=person, date__gte=start, date__lte=end).order_by('date'))
    if not days:
        return Answer(f'No shift activity is recorded for {person.full_name} {label}.', intent='person_activity')
    worked = [day for day in days if day.status != 'day_off']
    if not worked:
        return Answer(f'{person.full_name} had no working day {label}.', intent='person_activity')

    def total(field):
        return _hours(sum(getattr(day, field) or 0 for day in worked))

    # Without the idle reporter only online time is known, not active time.
    measured = all(day.idle_tracking for day in worked)
    parts = [f'{total("online_minutes")} online', f'{total("offline_minutes")} offline']
    if measured:
        parts = [f'{total("active_minutes")} active', f'{total("idle_minutes")} idle', *parts]
    text_out = f'{person.full_name}, {label} ({_plural(len(worked), "working day")}), during shift hours: ' + ', '.join(parts) + '.'
    if not measured:
        text_out += ' Keyboard and mouse idle time was not tracked for the whole period.'
    return Answer(
        text_out, items=[{'label': 'Shift Activity', 'detail': 'Open page', 'link': '/shift-activity'}],
        intent='person_activity',
    )


def answer_inactivity(text, role):
    if not re.search(r'\b(idle|offline|alerts?|inactivity)\b', text) \
            and not (re.search(r'\binactive\b', text) and _period(text)):
        return None
    from apps.integrations.models import ShiftInactivityAlert

    today = timezone.localdate()
    start, end, label = _period(text) or (today, today, 'today')
    alerts = ShiftInactivityAlert.objects.filter(
        inactive_since__date__gte=start, inactive_since__date__lte=end,
    ).select_related('employee').order_by('-inactive_since')
    for reason in ('idle', 'offline'):
        if re.search(rf'\b{reason}\b', text) and not re.search(r'\binactiv', text):
            alerts = alerts.filter(reason=reason)
    count = alerts.count()
    if not count:
        return Answer(f'No inactivity alerts {label}.', intent='inactivity')
    return Answer(
        f'{_plural(count, "inactivity alert")} {label}:{_listed(count)}',
        items=[{
            'label': alert.employee.full_name,
            'detail': f'{alert.get_reason_display()} from {timezone.localtime(alert.inactive_since):%d %b %H:%M}'
                      + (f' to {timezone.localtime(alert.resolved_at):%d %b %H:%M}' if alert.resolved_at else ', ongoing'),
            'link': '/shift-activity',
        } for alert in alerts[:MAX_LIST]],
        intent='inactivity',
    )


def answer_shifts(text, role):
    if not re.search(r'\bshifts?\b', text):
        return None
    from apps.organisations.models import Shift

    shifts = list(Shift.objects.order_by('start_time_ist'))
    if re.search(r'\b(by|per|each) shift\b', text) and re.search(PEOPLE, text):
        rows = [person.shift.name if person.shift else 'No shift' for person in _own_people().select_related('shift')]
        return Answer(f'{_plural(len(rows), "current employee")} by shift:', items=_breakdown(rows), intent='shifts')

    def words(name):
        return set(re.findall(r'[a-z]+|\d+', name.lower())) - {'shift'}

    asked = set(re.findall(r'[a-z]+|\d+', text))
    common = set.intersection(*(words(shift.name) for shift in shifts)) if len(shifts) > 1 else set()
    scores = {shift.pk: len((words(shift.name) - common - {'atlas'}) & asked) for shift in shifts}
    best = max(scores.values(), default=0)
    named = [shift for shift in shifts if best and scores[shift.pk] == best]
    if named and (re.search(PEOPLE, text) or re.search(COUNTING, text)):
        people = list(_own_people(shift__in=named).select_related('shift'))
        names = ', '.join(shift.name for shift in named)
        return Answer(
            f'{_plural(len(people), "current employee")} on {names}:{_listed(len(people))}' if people
            else f'No current employee is on {names}.',
            items=[_person_item(person, person.shift.name) for person in people[:MAX_LIST]], intent='shifts',
        )
    if re.search(r'\b(timings?|times?|hours|when|start|starts|end|ends|begin|begins)\b', text) or re.search(rf'{LISTING}|{COUNTING}', text):
        if people_named(text) and not named:
            return None
        chosen = named or shifts
        if not chosen:
            return Answer('No shifts are set up in the portal yet.', intent='shifts')
        return Answer(
            'Shift timings (Indian time):\n' + '\n'.join(
                f'- {shift.name}: {shift.start_time_ist:%H:%M} to {shift.end_time_ist:%H:%M}' for shift in chosen),
            intent='shifts',
        )
    return None


# ---------------------------------------------------------------------------
# Assets
# ---------------------------------------------------------------------------

def answer_asset_history(text, role):
    if not re.search(r'\b(history|previous|previously|before|earlier|past|used to have|had)\b', text):
        return None
    asset = _find_asset(text)
    if asset is None:
        return None
    from apps.allocation.models import AssetAllocation

    rows = list(AssetAllocation.objects.filter(asset=asset).select_related('employee').order_by('-assigned_date', '-pk'))
    name = f'{asset.asset_type.name} {asset.asset_id}'
    if not rows:
        return Answer(f'{name} has never been assigned to anyone in the portal.', intent='asset_history')
    return Answer(
        f'{name} has been assigned {_plural(len(rows), "time")}:{_listed(len(rows))}',
        items=[_person_item(
            row.employee,
            f'{_day(row.assigned_date)} to ' + ('now' if row.status == 'active' else _day(row.recovered_date)),
        ) for row in rows[:MAX_LIST]],
        intent='asset_history',
    )


def answer_asset_details(text, role):
    if re.search(rf'{OTHER_TOPICS}|\b(who|whose)\b', text) or not re.search(
            r'\b(about|details?|info|information|what is|what kind|specs?|specifications?|configuration|model|brand|status|'
            r'condition|ram|processor|location|where)\b', text):
        return None
    asset = _find_asset(text)
    if asset is None:
        return None
    from apps.allocation.models import AssetAllocation
    from apps.inventory.warranty import _attribute_names

    attrs = _attributes(asset, _attribute_names())
    holder = AssetAllocation.objects.filter(asset=asset, status='active').select_related('employee').first()
    facts = [
        ('Status', asset.get_status_display()),
        ('Assigned to', f'{holder.employee.full_name} (since {_day(holder.assigned_date)})' if holder else ''),
        ('Brand', attrs.get('Brand')),
        ('Model', attrs.get('Model')),
        ('Serial number', asset.serial_number),
        ('Processor', attrs.get('Processor')),
        ('RAM', attrs.get('RAM')),
        ('Screen size', attrs.get('Screen Size')),
        ('Condition', attrs.get('condition') or attrs.get('Asset Condition')),
        ('Location', asset.location.name if asset.location else ''),
    ]
    return Answer(
        f'{asset.asset_type.name} {asset.asset_id}\n' + '\n'.join(f'- {key}: {value}' for key, value in facts if value),
        items=[_asset_item(asset, 'Open device page')], intent='asset_details',
    )


def answer_people_without_asset(text, role):
    if re.search(OTHER_TOPICS, text) or not re.search(PEOPLE, text) or not re.search(
            r"\b(without|no|missing|not have|don't have|doesn't have|dont have|haven't got|hasn't got|not been (given|assigned))\b", text):
        return None
    types, label = _asset_types_for(text)
    if types is None and not re.search(r'\b(assets?|devices?|equipment)\b', text):
        return None
    from apps.allocation.models import AssetAllocation

    held = AssetAllocation.objects.filter(status='active')
    if types is not None:
        held = held.filter(asset__asset_type__in=types)
    people = list(_own_people().exclude(pk__in=held.values('employee_id')))
    noun = label or 'asset'
    if not people:
        return Answer(f'Every current employee has a {noun} assigned.', intent='people_without_asset')
    return Answer(
        f'{_plural(len(people), "current employee has", "current employees have")} no {noun} assigned:{_listed(len(people))}',
        items=[_person_item(person) for person in people[:MAX_LIST]], intent='people_without_asset',
    )


def answer_recent_allocations(text, role):
    returned = re.search(r'\b(returned|recovered|handed back|given back)\b', text)
    if not returned and not re.search(r'\b(assigned|issued|allocated|given|handed (out|over))\b', text):
        return None
    period = _period(text)
    if not period and re.search(r'\b(recent|recently|latest|lately)\b', text):
        today = timezone.localdate()
        period = (today - timedelta(days=30), today, 'in the last 30 days')
    if not period or re.search(OTHER_TOPICS, text):
        return None
    from apps.allocation.models import AssetAllocation

    start, end, label = period
    field = 'recovered_date' if returned else 'assigned_date'
    rows = AssetAllocation.objects.filter(**{f'{field}__gte': start, f'{field}__lte': end})
    types, type_label = _asset_types_for(text)
    if types is not None:
        rows = rows.filter(asset__asset_type__in=types)
    rows = list(rows.select_related('asset__asset_type', 'employee').order_by(f'-{field}', '-pk'))
    verb = 'returned' if returned else 'assigned'
    if not rows:
        return Answer(f'No {_type_label(type_label, 2)} were {verb} {label}.', intent='recent_allocations')
    return Answer(
        f'{len(rows)} {_type_label(type_label, len(rows))} {verb} {label}:{_listed(len(rows))}',
        items=[_asset_item(row.asset, f'{row.employee.full_name} · {_day(getattr(row, field))}') for row in rows[:MAX_LIST]],
        intent='recent_allocations',
    )


def answer_asset_search(text, role):
    """Assets by brand, breakdowns by brand/model/type/location/condition, and lists of assets by status."""
    if re.search(rf'{OTHER_TOPICS}|\b(who|whose)\b', text) or _find_asset(text):
        return None
    types, label = _asset_types_for(text)
    if types is None and not re.search(r'\b(assets?|devices?|equipment|hardware|brands?|models?)\b', text):
        return None
    from apps.inventory.models import Asset
    from apps.inventory.warranty import _attribute_names

    assets = Asset.objects.select_related('asset_type', 'location').order_by('asset_id')
    if types is not None:
        assets = assets.filter(asset_type__in=types)
    status, status_label = _status_in(text)
    names = _attribute_names()
    rows = [(asset, _attributes(asset, names)) for asset in assets]
    brand = next((item for item in sorted({str(attrs['Brand']) for _, attrs in rows if attrs['Brand']})
                  if re.search(rf'\b{re.escape(item.lower())}\b', text)), '')
    if brand:
        rows = [(asset, attrs) for asset, attrs in rows if str(attrs['Brand']).lower() == brand.lower()]
    if status:
        rows = [(asset, attrs) for asset, attrs in rows if asset.status == status]
    subject = ' '.join(filter(None, [brand, _type_label(label, len(rows)), status_label or '']))

    group = re.search(r'\b(?:by|per|each|which|what|most common) (brand|make|model|type|category|location|office|condition|status)s?\b', text)
    if group and not brand or group and group.group(1) not in ('brand', 'make'):
        key = group.group(1)
        value = {
            'brand': lambda asset, attrs: attrs['Brand'], 'make': lambda asset, attrs: attrs['Brand'],
            'model': lambda asset, attrs: attrs.get('Model'),
            'type': lambda asset, attrs: asset.asset_type.name, 'category': lambda asset, attrs: asset.asset_type.name,
            'location': lambda asset, attrs: asset.location.name if asset.location else '',
            'office': lambda asset, attrs: asset.location.name if asset.location else '',
            'condition': lambda asset, attrs: attrs.get('condition') or attrs.get('Asset Condition'),
            'status': lambda asset, attrs: asset.get_status_display(),
        }[key]
        if not rows:
            return Answer(f'There are no {subject}.', intent='asset_breakdown')
        return Answer(f'{len(rows)} {subject} by {key}:', items=_breakdown(value(*row) for row in rows), intent='asset_breakdown')

    listing = re.search(LISTING, text) and not re.search(COUNTING, text) and status
    if not brand and not listing:
        return None
    if not listing and brand and not status:
        counts = Counter(asset.get_status_display().lower() for asset, _ in rows)
        detail = ', '.join(f'{count} {key}' for key, count in counts.most_common())
        return Answer(f'You have {len(rows)} {subject}' + (f': {detail}.' if detail else '.'), intent='asset_search')
    if not rows:
        return Answer(f'There are no {subject}.', intent='asset_search')
    if not listing:
        return Answer(f'You have {len(rows)} {subject}.', intent='asset_search')
    if people_named(text):
        return None  # "which laptop is assigned to Asha?"
    return Answer(
        f'{len(rows)} {subject}:{_listed(len(rows))}',
        items=[_asset_item(asset, ' '.join(str(part) for part in (attrs['Brand'], attrs.get('Model') or '') if part))
               for asset, attrs in rows[:MAX_LIST]],
        intent='asset_search',
    )


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------

def answer_people_lists(text, role):
    if re.search(rf'{OTHER_TOPICS}|\b(clients?)\b', text) or _asset_types_for(text)[0] is not None:
        return None
    from apps.employees.models import Employee

    link = {'label': 'Employees', 'detail': 'Open the list', 'link': '/employees'}
    if re.search(r'\b(on leave|away)\b', text) and re.search(rf'\bwho\b|{LISTING}', text):
        people = list(_own_people(status='on_leave'))
        return Answer(
            f'{_plural(len(people), "employee is", "employees are")} on leave:' if people else 'Nobody is on leave.',
            items=[_person_item(person) for person in people[:MAX_LIST]], intent='people_list',
        )

    if re.search(r'\b(joined|new employees?|newest|recent joiners?)\b', text):
        named = people_named(text)
        if named:
            return None  # "when was Asha joined?" is about one person
        today = timezone.localdate()
        start, end, label = _period(text) or (today - timedelta(days=30), today, 'in the last 30 days')
        people = list(
            Employee.objects.filter(organisations__is_base=True, date_of_joining__gte=start, date_of_joining__lte=end)
            .distinct().order_by('-date_of_joining')
        )
        undated = _own_people(date_of_joining__isnull=True).count()
        note = f' {_plural(undated, "current employee has", "current employees have")} no joining date recorded.' if undated else ''
        return Answer(
            (f'{_plural(len(people), "employee")} joined {label}.' if people else f'Nobody has a joining date {label}.')
            + _listed(len(people)) + note,
            items=[_person_item(person, _day(person.date_of_joining)) for person in people[:MAX_LIST]], intent='people_list',
        )

    if re.search(r'\b(inactive|left|resigned)\b', text) and re.search(rf'\bwho\b|{LISTING}', text):
        people = list(Employee.objects.filter(organisations__is_base=True, status='inactive').distinct().order_by('full_name'))
        return Answer(
            f'{_plural(len(people), "employee is", "employees are")} marked inactive. Leaving dates may not be recorded:'
            if people else 'No employee is marked inactive.',
            items=[_person_item(person) for person in people[:MAX_LIST]], intent='people_list',
        )

    if re.search(r'\b(by|per|each) (department|core process|process|team)\b', text):
        rows = [person.get_core_process_code_display() for person in _own_people()]
        return Answer(f'{_plural(len(rows), "current employee")} by department:', items=[*_breakdown(rows), link], intent='headcount')
    if re.search(r'\b(by|per|each) (designation|role|job title)\b', text):
        rows = [person.designation for person in _own_people()]
        return Answer(f'{_plural(len(rows), "current employee")} by designation:', items=[*_breakdown(rows), link], intent='headcount')

    if re.search(PEOPLE, text) or re.search(r'\b(team|department)\b', text):
        code = next((code for pattern, code in DEPARTMENTS if re.search(pattern, text)), None)
        if code:
            people = list(_own_people(core_process_code=code))
            name = dict(Employee.CORE_PROCESS_CHOICES)[code]
            return Answer(
                f'{_plural(len(people), "current employee")} in {name}{":" if people else "."}{_listed(len(people))}',
                items=[_person_item(person) for person in people[:MAX_LIST]], intent='people_list',
            )
    return None


def answer_person_details(text, role):
    if re.search(rf"{OTHER_TOPICS}|\b(what|which)\b.*\b(have|has|laptops?|devices?|assets?)\b", text) or re.search(COUNTING, text):
        return None
    if not re.search(
            r"\b(who is|who's|about|details?|info|information|profile|designation|role|job|title|email|phone|contact|number|"
            r'shift|manager|department|process|team|employee id|joining date|join|joined|status|alias)\b', text):
        return None
    people = people_named(text)
    if not people:
        return None
    if len(people) > 1:
        return which_person(people, 'Tell me about {name}')
    person = people[0]
    facts = [
        ('Employee ID', person.employee_id),
        ('Alias', person.alias_name),
        ('Designation', person.designation),
        ('Department', person.get_core_process_code_display()),
        ('Status', person.get_status_display()),
        ('Work email', person.official_email),
        ('Contact number', person.contact_number),
        ('Shift', person.shift.name if person.shift else ''),
        ('Line manager', person.line_manager.full_name if person.line_manager else ''),
        ('Joined', _day(person.date_of_joining) if person.date_of_joining else ''),
    ]
    return Answer(
        f'{person.full_name}\n' + '\n'.join(f'- {key}: {value}' for key, value in facts if value),
        items=[_person_item(person, 'Open profile')], intent='person_details',
    )


MORE_HANDLERS = [
    answer_portal_users,
    answer_sops,
    answer_ticket_list,
    answer_license_holders,
    answer_asset_history,
    answer_people_without_asset,
    answer_recent_allocations,
    answer_asset_details,
    answer_person_activity,
    answer_inactivity,
    answer_people_lists,
    answer_shifts,
    answer_upcoming_joiners,
    answer_person_details,
    answer_asset_search,
    answer_organisations,
    answer_overview,
]
