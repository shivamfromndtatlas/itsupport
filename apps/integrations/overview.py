"""
One read-only summary of every connected app, for the Integrations dashboard.

Each app is summarised on its own: an app that is not set up or whose API
fails reports that in its own section and the others still load. Results are
cached for CACHE_SECONDS because some vendors meter API calls (Trellix bills
calls beyond the API allowance); the dashboard's Refresh button bypasses it.
"""
from collections import Counter
from datetime import date, timedelta

from django.core.cache import cache
from django.utils import timezone

CACHE_SECONDS = 15 * 60
CACHE_PREFIX = 'integrations-overview-'
TOP_N = 8
EVENT_LIMIT = 500
# ePO's syslog-style threat severity: lower is more severe.
TRELLIX_SEVERITY = {
    '0': 'Emergency', '1': 'Alert', '2': 'Critical', '3': 'Error',
    '4': 'Warning', '5': 'Notice', '6': 'Informational',
}


def _counts(values, top=None, other_label='Other'):
    """[{'name', 'count'}] sorted by count, blanks as 'Unknown', the tail folded into 'Other'."""
    counter = Counter((str(value).strip() or 'Unknown') for value in values)
    items = [{'name': name, 'count': count} for name, count in counter.most_common()]
    if top and len(items) > top:
        rest = sum(item['count'] for item in items[top - 1:])
        items = items[:top - 1] + [{'name': other_label, 'count': rest}]
    return items


RECENCY_BUCKETS = (
    ('Last 24 hours', timedelta(days=1)),
    ('1-7 days', timedelta(days=7)),
    ('8-30 days', timedelta(days=30)),
    ('31-90 days', timedelta(days=90)),
)


def _recency(timestamps):
    """How recently devices checked in, as ordered buckets."""
    from .views import parse_device_timestamp

    now = timezone.now()
    counts = {label: 0 for label, _ in RECENCY_BUCKETS}
    counts['Over 90 days'] = 0
    counts['Never / unknown'] = 0
    for value in timestamps:
        moment = parse_device_timestamp(value)
        if moment is None:
            counts['Never / unknown'] += 1
            continue
        age = now - moment
        label = next((name for name, limit in RECENCY_BUCKETS if age <= limit), 'Over 90 days')
        counts[label] += 1
    return [{'name': name, 'count': count} for name, count in counts.items()]


def _licence(source_key):
    """The licence record backed by this app (seats, issued breakdown, expiry), or None."""
    from apps.inventory.device_seats import device_usage_for, license_seats, license_source
    from apps.inventory.models import SoftwareLicense

    license_obj = next(
        (item for item in SoftwareLicense.objects.all() if license_source(item) == source_key), None,
    )
    if license_obj is None:
        return None
    used, available, usage = license_seats(license_obj, device_usage_for([license_obj]))
    return {
        'id': license_obj.id,
        'software_name': license_obj.software_name,
        'total_seats': license_obj.total_seats,
        'used_seats': used,
        'available_seats': available,
        'expiry_date': license_obj.expiry_date,
        'status': license_obj.status,
        'device_usage': {
            key: usage[key] for key in ('issued', 'not_issued', 'not_in_register', 'duplicate', 'no_agent')
        } if usage else None,
    }


def _connection_state(model, credential_fields):
    connection = model.objects.order_by('-updated_at').first()
    if connection is None or not connection.is_active:
        return None, 'Not set up'
    if not all(getattr(connection, field, None) for field in credential_fields):
        return None, 'Credentials missing'
    return connection, None


# --- per app -----------------------------------------------------------------


def _suremdm(refresh=False):
    from apps.inventory.device_seats import store_device_snapshot, suremdm_snapshot

    from .models import SureMDMConnection
    from .views import get_client, normalize_devices_with_groups

    connection, problem = _connection_state(SureMDMConnection, ('username', 'password', 'api_key'))
    if problem:
        return {'status': problem}
    devices = normalize_devices_with_groups(get_client(connection), limit=5000)
    # Same read keeps the licence seat usage current.
    if devices:
        store_device_snapshot(connection, suremdm_snapshot(devices))
    return {
        'metrics': {'devices': len(devices)},
        'licence': _licence('suremdm'),
        'charts': {
            'categories': _counts(d['category'] for d in devices),
            'platforms': _counts((d['platform'] for d in devices), top=TOP_N),
            'manufacturers': _counts((d['manufacturer'] for d in devices), top=TOP_N),
            'models': _counts((d['model'] for d in devices), top=TOP_N),
            'last_seen': _recency(d['last_seen'] for d in devices),
        },
    }


def _trellix(refresh=False):
    from apps.inventory.device_seats import store_device_snapshot

    from .models import TrellixConnection
    from .views import get_trellix_client, normalize_trellix_device, normalize_trellix_threat_event, parse_device_timestamp

    connection, problem = _connection_state(TrellixConnection, ('client_id', 'client_secret', 'api_key'))
    if problem:
        return {'status': problem}
    client = get_trellix_client(connection)
    devices = [normalize_trellix_device(raw) for raw in client.list_devices(limit=5000)]
    if devices:
        store_device_snapshot(connection, [
            {'id': d['trellix_device_id'], 'name': d['name'], 'serial_number': d['serial_number'],
             'has_agent': bool(d['agent_version'])}
            for d in devices
        ])

    events = [normalize_trellix_threat_event(raw) for raw in client.list_threat_events(limit=EVENT_LIMIT)]
    since = timezone.now() - timedelta(days=30)
    recent = []
    for event in events:
        moment = parse_device_timestamp(event['detected_at'])
        if moment and moment >= since:
            recent.append((moment, event))
    per_day = Counter(timezone.localtime(moment).date() for moment, _ in recent)
    today = timezone.localdate()
    days = [today - timedelta(days=offset) for offset in range(29, -1, -1)]

    with_agent = [d for d in devices if d['agent_version']]
    return {
        'metrics': {
            'devices': len(devices),
            'with_agent': len(with_agent),
            'without_agent': len(devices) - len(with_agent),
            'events_30d': len(recent),
            # The API returns newest first up to EVENT_LIMIT, so a full page means "at least".
            'events_capped': len(events) >= EVENT_LIMIT,
            'threat_devices_30d': len({event['device_name'] for _, event in recent if event['device_name']}),
        },
        'licence': _licence('trellix'),
        'charts': {
            'managed': _counts(d['managed_status'] for d in devices),
            'os': _counts((d['platform'] for d in devices), top=TOP_N),
            'agent_versions': _counts((d['agent_version'] or 'No agent' for d in devices), top=TOP_N),
            'last_communication': _recency(d['last_communication'] for d in devices),
            'events_per_day': [{'name': day.isoformat(), 'count': per_day.get(day, 0)} for day in days],
            'event_severity': _counts(
                TRELLIX_SEVERITY.get(str(event['severity']).strip(), event['severity']) for _, event in recent
            ),
            'event_types': _counts((event['threat_type'] or 'Operational' for _, event in recent), top=TOP_N),
            'event_actions': _counts((event['action_taken'] for _, event in recent), top=TOP_N),
            'top_event_devices': _counts((event['device_name'] for _, event in recent), top=TOP_N),
        },
    }


def _teamviewer(refresh=False):
    from .models import TeamViewerConnection
    from .views import get_teamviewer_client, normalize_teamviewer_device

    connection, problem = _connection_state(TeamViewerConnection, ('api_token',))
    if problem:
        return {'status': problem}
    raw_devices, managed_groups_error = get_teamviewer_client(connection).list_devices()
    devices = [normalize_teamviewer_device(raw) for raw in raw_devices]
    online = sum(1 for d in devices if str(d['online_state']).lower() == 'online')
    result = {
        'metrics': {
            'devices': len(devices),
            'online': online,
            'offline': len(devices) - online,
            'assigned': sum(1 for d in devices if d['assigned_to']),
        },
        'charts': {
            'online_states': _counts(d['online_state'] for d in devices),
            'sources': _counts(
                ('Classic (Computers & Contacts)' if d['source'] == 'classic' else 'Remote Management')
                for d in devices
            ),
            'last_seen': _recency(d['last_seen'] for d in devices if str(d['online_state']).lower() != 'online'),
        },
    }
    if managed_groups_error:
        result['warning'] = 'Remote Management devices could not be listed with this token.'
    return result


def _synthesia(refresh=False):
    from .models import SynthesiaConnection
    from .views import compute_synthesia_cycle_usage, get_synthesia_client, normalize_synthesia_video

    connection, problem = _connection_state(SynthesiaConnection, ('api_key',))
    if problem:
        return {'status': problem}
    videos = [normalize_synthesia_video(v) for v in get_synthesia_client(connection).list_all_videos(max_videos=2000)]
    estimated, cycle_start, _ = compute_synthesia_cycle_usage(connection, videos)
    used = connection.credits_used_override if connection.credits_used_override is not None else estimated

    today = timezone.localdate()
    months = []
    year, month = today.year, today.month
    for _ in range(12):
        months.append(f'{year:04d}-{month:02d}')
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    months.reverse()
    per_month = {key: {'name': key, 'videos': 0, 'credits': 0, 'minutes': 0.0} for key in months}
    for video in videos:
        key = (video['created_at'] or '')[:7]
        if key in per_month:
            per_month[key]['videos'] += 1
            per_month[key]['credits'] += video['credits_used'] or 0
            per_month[key]['minutes'] += round((video['duration_seconds'] or 0) / 60, 1)
    for row in per_month.values():
        row['minutes'] = round(row['minutes'], 1)

    return {
        'metrics': {
            'videos': len(videos),
            'published': sum(1 for v in videos if v['status'] == 'complete'),
            'total_minutes': round(sum(v['duration_seconds'] or 0 for v in videos) / 60, 1),
            'credits_used_cycle': used,
            'credits_used_is_estimate': connection.credits_used_override is None,
            'credit_allowance': connection.credit_allowance,
            'plan_name': connection.plan_name,
            'billing_period': connection.billing_period,
            'cycle_started_on': cycle_start,
            'renews_on': connection.billing_cycle_renews_on,
        },
        'charts': {
            'per_month': list(per_month.values()),
            'statuses': _counts(v['status'] or 'unknown' for v in videos),
            'visibility': _counts(v['visibility'] for v in videos),
        },
    }


def _warranty(refresh=False):
    """Dell / Lenovo warranty lookups already stored against assets (no API call)."""
    from apps.inventory.models import AssetSupportInfo

    from .models import DellSupportConnection

    connection = DellSupportConnection.objects.order_by('-updated_at').first()
    records = list(AssetSupportInfo.objects.select_related('asset'))
    today = timezone.localdate()
    status_counts = Counter()
    expiring = []
    end_by_quarter = Counter()
    for record in records:
        if record.fetch_status != 'success':
            status_counts['Lookup failed' if record.fetch_status == 'error' else 'Not looked up'] += 1
            continue
        end_text = (record.warranty or {}).get('end_date')
        try:
            end = date.fromisoformat(str(end_text)[:10]) if end_text else None
        except ValueError:
            end = None
        if end is None:
            status_counts['Unknown'] += 1
        elif end < today:
            status_counts['Expired'] += 1
        elif end <= today + timedelta(days=90):
            status_counts['Expiring in 90 days'] += 1
            expiring.append({
                'asset_id': record.asset.asset_id, 'asset_pk': record.asset_id,
                'product': record.product_name, 'end_date': end, 'days_left': (end - today).days,
            })
        else:
            status_counts['Active'] += 1
        if end and end >= today:
            end_by_quarter[f'{end.year} Q{(end.month - 1) // 3 + 1}'] += 1

    order = ['Active', 'Expiring in 90 days', 'Expired', 'Unknown', 'Lookup failed', 'Not looked up']
    return {
        'status': None if connection and connection.is_active else 'Not set up',
        'metrics': {
            'assets_checked': len(records),
            'active': status_counts['Active'] + status_counts['Expiring in 90 days'],
            'expiring_90d': status_counts['Expiring in 90 days'],
            'expired': status_counts['Expired'],
        },
        'charts': {
            'status': [{'name': name, 'count': status_counts[name]} for name in order if status_counts[name]],
            'manufacturers': _counts(r.get_manufacturer_display() or r.manufacturer for r in records),
            'ending_by_quarter': [{'name': k, 'count': end_by_quarter[k]} for k in sorted(end_by_quarter)][:12],
        },
        'expiring': sorted(expiring, key=lambda item: item['days_left']),
    }


def _google_workspace(refresh=False):
    """
    Users, devices and Drive sharing across every connected Workspace domain. Reads
    through the same caches as the Google Workspace pages, so opening both costs
    one set of Google calls.
    """
    from .google_workspace import GoogleWorkspaceError, build_directory
    from .google_workspace_devices import cloud_fleet_devices, merge_devices, normalize_mobile_device
    from .models import DriveSharingScan, GoogleWorkspaceConnection
    from .views_google_workspace import (
        DIRECTORY_CACHE_SECONDS,
        directory_cache_key,
        get_google_workspace_client,
    )

    connections = list(GoogleWorkspaceConnection.objects.filter(is_active=True).exclude(service_account_json=''))
    if not connections:
        return {'status': 'Not set up'}

    def cached(key, load):
        value = None if refresh else cache.get(key)
        if value is None:
            value = load()
            cache.set(key, value, DIRECTORY_CACHE_SECONDS)
        return value

    users, groups, device_rows, problems, seen_devices = {}, {}, [], [], set()
    domains = []
    for connection in connections:
        client = get_google_workspace_client(connection)
        try:
            directory = cached(directory_cache_key(connection), lambda: {
                'ok': True, 'error': '', 'fetched_at': timezone.now().isoformat(),
                **build_directory(client, connection.domain),
            })
            domains.append({'name': connection.domain, 'count': len(directory['users'])})
            for user in directory['users']:
                users.setdefault(user['id'], user)
            for group in directory['groups']:
                groups.setdefault(group['email'].lower(), group)
        except GoogleWorkspaceError as exc:
            problems.append(f'{connection.domain} directory: {exc}')
        for name, key, load in (
            ('mobile', f'google-workspace:mobile-devices:{connection.pk}',
             lambda: client.list_all_mobile_devices()),
            ('cloud_identity', f'google-workspace:cloud-devices:{connection.pk}',
             lambda: client.cloud_identity_devices()),
        ):
            try:
                raw = cached(key, load)
            except GoogleWorkspaceError as exc:
                problems.append(f'{connection.domain} {"mobile devices" if name == "mobile" else "computers"}: {exc}')
                continue
            rows = [normalize_mobile_device(item) for item in raw] if name == 'mobile' else cloud_fleet_devices(raw)
            for row in rows:
                # Two domains in one Google account return the same devices.
                identity = (name, row['device_id'])
                if row['device_id'] and identity in seen_devices:
                    continue
                seen_devices.add(identity)
                device_rows.append(row)
    if not users and not device_rows and problems:
        raise RuntimeError('; '.join(problems))

    people = list(users.values())
    active = [u for u in people if not u['suspended'] and not u['archived']]
    devices = merge_devices(device_rows)

    today = timezone.localdate()
    months = []
    year, month = today.year, today.month
    for _ in range(12):
        months.append(f'{year:04d}-{month:02d}')
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    months.reverse()
    created = Counter((u['created_at'] or '')[:7] for u in people)

    scan = DriveSharingScan.objects.filter(status='completed').order_by('-finished_at').first()
    sharing = None
    if scan:
        shares = list(scan.shares.values('audience', 'owner_email', 'file_id'))
        audience_labels = dict(scan.shares.model.AUDIENCE_CHOICES)
        outside = [share for share in shares if share['audience'] in ('external', 'anyone')]
        sharing = {
            'scanned_at': scan.finished_at,
            'users_scanned': scan.users_scanned,
            'shares': len(shares),
            'outside_shares': len(outside),
            'outside_files': len({share['file_id'] for share in outside}),
            'audience': _counts(audience_labels.get(share['audience'], share['audience']) for share in shares),
            'top_outside_owners': _counts((share['owner_email'] or 'Shared drives' for share in outside), top=TOP_N),
        }

    result = {
        'metrics': {
            'users': len(people),
            'active_users': len(active),
            'suspended': sum(1 for u in people if u['suspended']),
            'archived': sum(1 for u in people if u['archived']),
            'admins': sum(1 for u in active if u['is_admin'] or u['is_delegated_admin']),
            'two_sv_enrolled': sum(1 for u in active if u['is_enrolled_in_2sv']),
            'never_signed_in': sum(1 for u in active if not u['last_login_at']),
            'groups': len(groups),
            'devices': len(devices),
            'domains': len(connections),
        },
        'charts': {
            'domains': domains,
            'two_sv': [
                {'name': 'Enrolled in 2-step verification', 'count': sum(1 for u in active if u['is_enrolled_in_2sv'])},
                {'name': 'Not enrolled', 'count': sum(1 for u in active if not u['is_enrolled_in_2sv'])},
            ],
            'last_sign_in': _recency(u['last_login_at'] for u in active),
            'new_accounts': [{'name': key, 'count': created.get(key, 0)} for key in months],
            'device_types': _counts(
                'Mobile' if d['category'] == 'mobile' else ('Laptop' if d.get('form_factor') == 'laptop' else 'Other computer')
                for d in devices
            ),
            'device_platforms': _counts((d['platform'] for d in devices), top=TOP_N),
            'device_last_sync': _recency(d['last_sync'] for d in devices),
        },
        'sharing': sharing,
    }
    if problems:
        result['warning'] = 'Some Google data could not be read: ' + '; '.join(problems)
    return result


APPS = (
    ('suremdm', 'SureMDM', 'Mobile device management', _suremdm),
    ('trellix', 'Trellix', 'Endpoint security', _trellix),
    ('teamviewer', 'TeamViewer', 'Remote access', _teamviewer),
    ('synthesia', 'Synthesia', 'AI video', _synthesia),
    ('google_workspace', 'Google Workspace', 'Users, devices and Drive sharing', _google_workspace),
    ('warranty', 'Dell / Lenovo Warranty', 'Manufacturer support', _warranty),
)


def _section(key, label, description, build, refresh):
    cache_key = CACHE_PREFIX + key
    if not refresh:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached
    section = {'key': key, 'label': label, 'description': description}
    try:
        section.update(build(refresh=refresh))
    except Exception as exc:  # one app's failure must not blank the dashboard
        section['status'] = 'Error'
        section['error'] = str(exc) or exc.__class__.__name__
    section.setdefault('status', None)
    section['connected'] = section['status'] is None
    section['fetched_at'] = timezone.now()
    # Don't keep a failure for the full window: retry on the next load.
    cache.set(cache_key, section, CACHE_SECONDS if section['status'] != 'Error' else 60)
    return section


def build_overview(refresh=False):
    return {
        'apps': [_section(*app, refresh=refresh) for app in APPS],
        'cache_minutes': CACHE_SECONDS // 60,
    }
