"""
Offline portal assistant: answers a fixed set of question types from the
portal's own database. No external service is called.

Each question is matched against the handlers in HANDLERS, in order; the first
one that recognises it answers. A handler gets the normalised question and
returns an Answer, or None when the question isn't one it handles.

Supported questions (examples are in EXAMPLES):
  * asset counts by type and status   - "how many laptops are in stock?"
  * who holds an asset                - "who has laptop LAP1234?"
  * what an employee holds            - "what devices does Alex Sample have?"
  * employee counts                   - "how many active employees?"
  * licence seats                     - "how many Trellix licences are left?"
  * warranty                          - "how many laptops are out of warranty?",
                                        "which warranties expire in the next 60 days?",
                                        "warranty of TAG5678"
  * tickets                           - "how many open tickets?"
  * onboarding                        - "how many onboarding requests are pending?"
more_answers.py adds further types, which are tried first, and saved_answers.py the
questions super admins add on the Chat Answers page.
"""
import re
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

EXAMPLES = [
    'How many laptops are in stock?',
    'How many laptops do we have in total?',
    'Who has laptop LAP1234?',
    'What devices does Alex Sample have?',
    'How many active employees are there?',
    'How many Trellix licences are left?',
    'How many laptops are out of warranty?',
    'Which warranties expire in the next 90 days?',
    'How many open tickets are there?',
    'How many onboarding requests are pending?',
    'Which laptops are in stock?',
    'Laptops by brand',
    'Who has no laptop?',
    'What was assigned this month?',
    'Tell me about LAP1234',
    'Who had LAP1234 before?',
    'Who is on leave?',
    'Who joined in the last 90 days?',
    'How many people are in finance?',
    'What are the shift timings?',
    'Who was idle yesterday?',
    'Show open tickets',
    'Give me a summary',
]

MAX_LIST = 15


@dataclass
class Answer:
    text: str
    items: list = field(default_factory=list)  # [{"label": str, "detail": str, "link": str}]
    intent: str = ''

    def as_dict(self):
        return {'text': self.text, 'items': self.items, 'intent': self.intent}


def _plural(count, word, plural=None):
    return f'{count} {word if count == 1 else (plural or word + "s")}'


def _normalise(question):
    text = str(question or '').lower()
    text = text.replace('licence', 'license')
    return re.sub(r'\s+', ' ', re.sub(r"[^a-z0-9\s./'-]", ' ', text)).strip()


# ---------------------------------------------------------------------------
# Asset types and statuses
# ---------------------------------------------------------------------------

# Words people use -> keywords matched against asset type names.
TYPE_SYNONYMS = {
    'laptop': ('laptop', 'notebook'),
    'notebook': ('laptop', 'notebook'),
    'monitor': ('screen', 'monitor', 'display'),
    'screen': ('screen', 'monitor', 'display'),
    'display': ('screen', 'monitor', 'display'),
    'headset': ('headset', 'headphone'),
    'headphone': ('headset', 'headphone'),
    'mouse': ('mouse',),
    'mice': ('mouse',),
    'keyboard': ('keyboard',),
    'bag': ('bag', 'backpack', 'bagpack'),
    'backpack': ('bag', 'backpack', 'bagpack'),
    'bagpack': ('bag', 'backpack', 'bagpack'),
    'phone': ('phone', 'mobile'),
    'mobile': ('phone', 'mobile'),
    'arm': ('arm',),
}

# The singular noun to answer with for each word above.
CANONICAL_NOUN = {'mice': 'mouse', 'notebook': 'laptop', 'backpack': 'bag', 'bagpack': 'bag', 'headphone': 'headset',
                  'mobile': 'phone', 'arm': 'monitor arm'}

STATUS_WORDS = [
    # (regex, asset status, how to say it)
    (r'\b(in stock|stock|available|spare|unassigned|not assigned|free|unused)\b', 'available', 'in stock'),
    (r'\b(assigned|issued|allocated|in use|given)\b', 'assigned', 'assigned to employees'),
    (r'\b(repair|maintenance|broken|faulty)\b', 'maintenance', 'under maintenance'),
    (r'\b(retired|disposed|scrapped)\b', 'retired', 'retired'),
]


def _asset_types_for(text):
    """(matching AssetType queryset, label) for the type the question names, or (None, None)."""
    from apps.inventory.models import AssetType

    words = re.findall(r'[a-z]+', text)
    if re.search(r'\barms?\b', text):
        words = ['arm']  # "monitor arms" are not monitors
    for word in words:
        singular = word[:-2] if word.endswith('es') and word[:-2] in TYPE_SYNONYMS else word.rstrip('s')
        keywords = TYPE_SYNONYMS.get(word) or TYPE_SYNONYMS.get(singular)
        if not keywords:
            continue
        query = Q()
        for keyword in keywords:
            query |= Q(name__icontains=keyword)
        types = AssetType.objects.filter(query)
        if word in ('monitor', 'screen', 'display') or singular in ('monitor', 'screen', 'display'):
            types = types.exclude(name__icontains='arm')
        noun = CANONICAL_NOUN.get(singular, singular)
        for kind in ('wireless', 'wired'):
            if re.search(rf'\b{kind}\b', text) and types.filter(name__icontains=kind).exists():
                types, noun = types.filter(name__icontains=kind), f'{kind} {noun}'
        if types.exists():
            return types, noun
    # Any asset type named outright, e.g. "extended screens".
    for asset_type in AssetType.objects.all():
        if asset_type.name.lower() in text or asset_type.name.lower().rstrip('s') in text:
            return AssetType.objects.filter(pk=asset_type.pk), asset_type.name.lower()
    return None, None


def _status_in(text):
    for pattern, status, label in STATUS_WORDS:
        if re.search(pattern, text):
            return status, label
    return None, None


def _type_label(label, count):
    label = label or 'asset'
    if count == 1:
        return label
    if label.endswith('ouse'):
        return label[:-4] + 'ice'
    return label if label.endswith('s') else label + 's'


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def answer_asset_count(text):
    if not re.search(r'\b(how many|number of|count|total|do we have|in stock)\b', text):
        return None
    if re.search(r'\b(warranty|license|ticket|employee|onboarding|joiner)\b', text):
        return None
    from apps.inventory.models import Asset

    types, label = _asset_types_for(text)
    if types is None and not re.search(r'\b(asset|device|item|equipment|hardware)s?\b', text):
        return None
    assets = Asset.objects.all()
    if types is not None:
        assets = assets.filter(asset_type__in=types)
    status, status_label = _status_in(text)

    if status:
        count = assets.filter(status=status).count()
        total = assets.count()
        return Answer(
            f'You have {count} {_type_label(label, count)} {status_label}, out of {total} in total.',
            intent='asset_count',
        )

    total = assets.count()
    by_status = {key: assets.filter(status=key).count() for key in ('available', 'assigned', 'maintenance', 'retired')}
    parts = [f"{by_status['available']} in stock", f"{by_status['assigned']} assigned"]
    if by_status['maintenance']:
        parts.append(f"{by_status['maintenance']} under maintenance")
    if by_status['retired']:
        parts.append(f"{by_status['retired']} retired")
    text_out = f'You have {total} {_type_label(label, total)} in total: ' + ', '.join(parts) + '.'
    items = []
    if types is None:
        from django.db.models import Count

        for row in assets.values('asset_type__name').annotate(n=Count('id')).order_by('-n'):
            items.append({'label': row['asset_type__name'], 'detail': str(row['n']), 'link': '/inventory/assets'})
    return Answer(text_out, items=items, intent='asset_count')


def _find_asset(text):
    from apps.inventory.models import Asset

    for token in sorted(set(re.findall(r'[a-z0-9_-]{5,}', text)), key=len, reverse=True):
        asset = (
            Asset.objects.filter(Q(asset_id__iexact=token) | Q(serial_number__iexact=token))
            .select_related('asset_type').first()
        )
        if asset:
            return asset
    return None


def answer_asset_holder(text):
    if not re.search(r'\b(who has|who is using|who holds|assigned to whom|whose|who owns|where is)\b', text):
        return None
    asset = _find_asset(text)
    if asset is None:
        return Answer(
            "I couldn't find that asset. Ask with its asset ID or serial number, e.g. \"Who has laptop LAP1234?\"",
            intent='asset_holder',
        )
    from apps.allocation.models import AssetAllocation

    allocation = (
        AssetAllocation.objects.filter(asset=asset, status='active').select_related('employee').first()
    )
    link = f'/inventory/assets/{asset.pk}'
    name = f'{asset.asset_type.name} {asset.asset_id}'
    if allocation:
        since = allocation.assigned_date.strftime('%d %b %Y') if allocation.assigned_date else 'an unknown date'
        return Answer(
            f'{name} is assigned to {allocation.employee.full_name} (since {since}).',
            items=[{'label': name, 'detail': 'Open device page', 'link': link}],
            intent='asset_holder',
        )
    return Answer(
        f'{name} is not assigned to anyone. Its status is "{asset.get_status_display()}".',
        items=[{'label': name, 'detail': 'Open device page', 'link': link}],
        intent='asset_holder',
    )


def answer_employee_assets(text):
    if not re.search(r'\b(what|which)\b.*\b(does|do|has|have|is using|assigned)\b', text) and 'assets of' not in text \
            and 'devices of' not in text:
        return None
    if not re.search(r'\b(device|laptop|asset|equipment|item|hardware|have|has)s?\b', text):
        return None
    from .more_answers import people_named, which_person

    people = people_named(text)
    if not people:
        return None
    if len(people) > 1:
        return which_person(people, 'What devices does {name} have?')
    employee = people[0]
    from apps.allocation.models import AssetAllocation

    allocations = (
        AssetAllocation.objects.filter(employee=employee, status='active')
        .select_related('asset__asset_type').order_by('asset__asset_type__name')
    )
    types, label = _asset_types_for(text)
    if types is not None:
        allocations = allocations.filter(asset__asset_type__in=types)
    noun = label or 'asset'
    items = [
        {
            'label': f'{allocation.asset.asset_type.name} {allocation.asset.asset_id}',
            'detail': f"since {allocation.assigned_date.strftime('%d %b %Y')}" if allocation.assigned_date else '',
            'link': f'/inventory/assets/{allocation.asset.pk}',
        }
        for allocation in allocations
    ]
    if not items:
        return Answer(f'{employee.full_name} has no {_type_label(noun, 2)} assigned right now.', intent='employee_assets')
    return Answer(
        f'{employee.full_name} has {len(items)} {_type_label(noun, len(items))} assigned:',
        items=items,
        intent='employee_assets',
    )


def answer_employee_count(text):
    if not re.search(r'\b(employee|staff|people|team member)s?\b', text):
        return None
    if not re.search(r'\b(how many|number of|count|total)\b', text):
        return None
    from apps.employees.models import Employee

    base = Employee.objects.filter(organisations__is_base=True).distinct()
    current = base.filter(status__in=('active', 'on_leave')).count()
    on_leave = base.filter(status='on_leave').count()
    inactive = base.exclude(status__in=('active', 'on_leave')).count()
    clients = Employee.objects.exclude(organisations__is_base=True).distinct().count()
    if re.search(r'\binactive\b', text):
        return Answer(f'There are {_plural(inactive, "inactive employee")} in your organisation.', intent='employee_count')
    if re.search(r'\bclient\b', text):
        return Answer(f'There are {_plural(clients, "client employee")}.', intent='employee_count')
    if re.search(r'\b(on leave|leave)\b', text):
        return Answer(f'{_plural(on_leave, "employee is", "employees are")} on leave.', intent='employee_count')
    return Answer(
        f'You have {_plural(current, "current employee")} ({on_leave} of them on leave). '
        f'There are also {inactive} inactive and {clients} client employees.',
        items=[{'label': 'Employees', 'detail': 'Open the list', 'link': '/employees'}],
        intent='employee_count',
    )


def answer_licenses(text):
    if not re.search(r'\b(license|seat|subscription)s?\b', text):
        return None
    from apps.inventory.device_seats import device_usage_for, license_seats
    from apps.inventory.models import SoftwareLicense

    licenses = list(SoftwareLicense.objects.all().order_by('software_name'))
    if not licenses:
        return Answer('No software licences are recorded in the portal yet.', intent='licenses')
    named = [
        license_obj for license_obj in licenses
        if any(
            re.search(rf'\b{re.escape(word)}\b', text)
            for word in re.findall(r'[a-z0-9]{3,}', license_obj.software_name.lower().replace('licence', 'license'))
            if word not in ('license', 'software', 'edition', 'plan', 'the', 'and', 'for', 'pro', 'standard')
        )
    ]
    usage = device_usage_for(named or licenses)

    def describe(license_obj):
        used, available, _ = license_seats(license_obj, usage)
        if license_obj.is_unlimited:
            return used, None, f'{used} in use (unlimited)'
        return used, available, f'{used} of {license_obj.total_seats} seats used, {available} left'

    if re.search(r'\b(expir|renew)', text):
        today = timezone.localdate()
        soon = [item for item in licenses if item.expiry_date and item.expiry_date <= today + timedelta(days=90)]
        if not soon:
            return Answer('No licence expires in the next 90 days.', intent='licenses')
        soon.sort(key=lambda item: item.expiry_date)
        return Answer(
            f'{_plural(len(soon), "licence")} expire within 90 days (or already have):',
            items=[{'label': item.software_name, 'detail': item.expiry_date.strftime('%d %b %Y'), 'link': '/inventory/assets'}
                   for item in soon[:MAX_LIST]],
            intent='licenses',
        )

    if len(named) == 1:
        license_obj = named[0]
        _, _, summary = describe(license_obj)
        expiry = f" It expires on {license_obj.expiry_date.strftime('%d %b %Y')}." if license_obj.expiry_date else ''
        return Answer(f'{license_obj.software_name}: {summary}.{expiry}', intent='licenses')
    chosen = named or licenses
    return Answer(
        'Licence seats:',
        items=[{'label': item.software_name, 'detail': describe(item)[2], 'link': '/inventory/assets'} for item in chosen[:MAX_LIST]],
        intent='licenses',
    )


def answer_warranty(text):
    if not re.search(r'\b(warrant|guarantee)', text):
        return None
    from apps.inventory.warranty import warranty_rows

    rows = warranty_rows()
    asset = _find_asset(text)
    if asset is not None:
        row = next((item for item in rows if item['id'] == asset.pk), None)
        if row is None:
            return Answer(f'{asset.asset_id} is not a device the portal tracks warranty for.', intent='warranty')
        if not row['warranty_end_date']:
            return Answer(f'The warranty of {asset.asset_id} is not known yet.', intent='warranty')
        state = 'ended' if row['days_left'] < 0 else 'ends'
        return Answer(
            f"{row['asset_type']} {row['asset_id']} ({row['model'] or row['brand']}): "
            f"{row['warranty_plan'] or 'warranty'} {state} on {row['warranty_end_date']}"
            + (f" ({row['days_left']} days left)." if row['days_left'] >= 0 else '.'),
            items=[{'label': row['asset_id'], 'detail': 'Open device page', 'link': f"/inventory/assets/{row['id']}"}],
            intent='warranty',
        )

    types, label = _asset_types_for(text)
    if types is not None:
        type_names = set(types.values_list('name', flat=True))
        rows = [row for row in rows if row['asset_type'] in type_names]
    noun = _type_label(label or 'device', 2)

    days_match = re.search(r'(\d+)\s*(day|week|month)', text)
    if re.search(r'\b(expir|ending|end|renew|due)', text) and not re.search(r'\b(out of|expired|without)\b', text):
        days = 90
        if days_match:
            days = int(days_match.group(1)) * {'day': 1, 'week': 7, 'month': 30}[days_match.group(2)]
        elif 'this month' in text or 'next month' in text:
            days = 30
        soon = sorted(
            (row for row in rows if row['days_left'] is not None and 0 <= row['days_left'] <= days),
            key=lambda row: row['days_left'],
        )
        if not soon:
            return Answer(f'No {noun} warranty ends in the next {days} days.', intent='warranty')
        singular = noun[:-1] if noun.endswith('s') else noun
        return Answer(
            f'{_plural(len(soon), singular, noun)} {"has" if len(soon) == 1 else "have"} a warranty ending '
            f'in the next {days} days:',
            items=[{'label': f"{row['asset_id']} ({row['model'] or row['asset_type']})",
                    'detail': f"{row['warranty_end_date']} · {row['days_left']} days",
                    'link': f"/inventory/assets/{row['id']}"} for row in soon[:MAX_LIST]],
            intent='warranty',
        )

    expired = [row for row in rows if row['warranty_state'] == 'expired']
    active = [row for row in rows if row['warranty_state'] in ('active', 'expiring')]
    unknown = [row for row in rows if row['warranty_state'] == 'unknown']
    if re.search(r'\b(out of|expired|without|no)\b', text):
        return Answer(
            f'{len(expired)} of {len(rows)} {noun} are out of warranty.',
            items=[{'label': f"{row['asset_id']} ({row['model'] or row['asset_type']})",
                    'detail': f"ended {row['warranty_end_date']}", 'link': f"/inventory/assets/{row['id']}"}
                   for row in expired[:MAX_LIST]],
            intent='warranty',
        )
    return Answer(
        f'Of {len(rows)} {noun}, {len(active)} are under warranty, {len(expired)} are out of warranty '
        f'and {len(unknown)} are unknown.',
        items=[{'label': 'Warranty Look-up', 'detail': 'Open the full list', 'link': '/inventory/warranty'}],
        intent='warranty',
    )


def answer_tickets(text):
    if not re.search(r'\bticket', text):
        return None
    from apps.tickets.models import Ticket

    tickets = Ticket.objects.all()
    for priority in ('critical', 'high', 'medium', 'low'):
        if re.search(rf'\b{priority}\b', text):
            tickets = tickets.filter(priority=priority)
            break
    open_count = tickets.filter(status='open').count()
    progress = tickets.filter(status='in_progress').count()
    if re.search(r'\b(resolved|closed|done)\b', text):
        resolved = tickets.filter(status__in=('resolved', 'closed')).count()
        return Answer(f'{_plural(resolved, "ticket")} resolved or closed.', intent='tickets')
    return Answer(
        f'There are {_plural(open_count, "open ticket")} and {progress} in progress.',
        items=[{'label': 'Tickets', 'detail': 'Open the list', 'link': '/tickets'}],
        intent='tickets',
    )


def answer_onboarding(text):
    if not re.search(r'\b(onboard|joiner|new hire|joining)', text):
        return None
    from apps.onboarding.models import NewJoinerRequest

    pending = NewJoinerRequest.objects.filter(status='pending').order_by('created_at') \
        if hasattr(NewJoinerRequest, 'created_at') else NewJoinerRequest.objects.filter(status='pending')
    count = pending.count()
    return Answer(
        f'{_plural(count, "onboarding request is", "onboarding requests are")} waiting for confirmation.',
        items=[{'label': request.full_name, 'detail': 'Pending', 'link': '/onboarding'} for request in pending[:MAX_LIST]],
        intent='onboarding',
    )


def answer_not_found(text):
    """A question about one person or asset that no other handler could find."""
    if not re.search(r'^(tell me about|details (of|for|about)|who is|who had|history of)\b'
                     r'|\b(what|which) (devices?|laptops?|assets?|equipment)\b.*\b(have|has)\b', text):
        return None
    return Answer(
        "I couldn't find that person or asset in the portal. Check the spelling, or use the full name, asset ID or "
        'serial number.',
        intent='not_found',
    )


def answer_help(text):
    if not re.search(r'\b(help|what can you|how do i use|examples?|hi|hello|hey)\b', text):
        return None
    return Answer(
        'I answer questions from the portal\'s own data: assets and who holds them, employees, shifts and activity, '
        'licences, warranty, tickets, onboarding, clients and SOPs. Try one of these:',
        items=[{'label': example, 'detail': '', 'link': ''} for example in EXAMPLES],
        intent='help',
    )


HANDLERS = [
    answer_warranty,
    answer_licenses,
    answer_tickets,
    answer_onboarding,
    answer_asset_holder,
    answer_employee_count,
    answer_employee_assets,
    answer_asset_count,
]


def built_in_answer(question, role=None):
    """The answer from the portal's own data, or None when no handler recognises the question."""
    from .more_answers import IT_ROLES, MORE_HANDLERS

    text = _normalise(question)
    for handler in MORE_HANDLERS:
        result = handler(text, role)
        if result is not None:
            return result
    for handler in HANDLERS:
        result = handler(text)
        if result is not None:
            # The Warranty Look-up page is limited to IT and super admins.
            if result.intent == 'warranty' and role not in IT_ROLES:
                return Answer('Warranty details are only available to IT and super admins.', intent='warranty')
            return result
    return None


def answer(question, role=None):
    """Answer a question for a user with `role`; without one, restricted topics are refused."""
    from .saved_answers import did_you_mean, same_question, similar_question

    text = _normalise(question)
    if not text:
        return Answer('Ask me something about the portal, e.g. "How many laptops are in stock?"', intent='empty')
    result = (
        same_question(question, role)
        or built_in_answer(question, role)
        or similar_question(question, role)
        or answer_not_found(text)
        or answer_help(text)
    )
    if result is not None:
        return result
    close = did_you_mean(question, role)
    if close:
        return Answer(
            "I don't have an answer to that. Did you mean one of these?",
            items=[{'label': item, 'detail': '', 'link': ''} for item in close],
            intent='unknown',
        )
    return Answer(
        "Sorry, I can't answer that yet. I know about assets and who holds them, employees, shifts and "
        'activity, licences, warranty, tickets, onboarding, clients and SOPs. For example:',
        items=[{'label': example, 'detail': '', 'link': ''} for example in EXAMPLES[:5]],
        intent='unknown',
    )
