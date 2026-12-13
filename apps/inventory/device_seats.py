"""
Seat usage for licences that are consumed per enrolled device (SureMDM, Trellix).

These products use one seat per device running their agent, whether or not that
device is issued to anyone, so usage comes from the vendor's device list rather
than from hand-made licence allocations. The device list is snapshotted on the
vendor's connection; who holds each device is resolved against the asset
register on every read, so issuing or recovering a laptop shows up immediately.
"""
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from apps.integrations.models import SureMDMConnection, TrellixConnection

from .models import Asset, SoftwareLicense

SNAPSHOT_MAX_AGE = timedelta(minutes=10)
DEVICE_LIMIT = 5000
# After a failed refresh, serve the last snapshot for a while instead of making
# every page load wait on an unreachable vendor API.
REFRESH_RETRY_SECONDS = 120


def suremdm_snapshot(devices):
    return [
        {'id': device['suremdm_device_id'], 'name': device['name'], 'serial_number': device['serial_number']}
        for device in devices
    ]


def _fetch_suremdm(connection):
    from apps.integrations.suremdm import SureMDMError
    from apps.integrations.views import get_client, normalize_device

    try:
        raw_devices = get_client(connection).list_devices(limit=DEVICE_LIMIT)
    except SureMDMError:
        return []
    return suremdm_snapshot(normalize_device(raw) for raw in raw_devices)


def _fetch_trellix(connection):
    from apps.integrations.trellix import TrellixError
    from apps.integrations.views import get_trellix_client, normalize_trellix_device

    try:
        raw_devices = get_trellix_client(connection).list_devices(limit=DEVICE_LIMIT)
    except TrellixError:
        return []
    return [
        {
            'id': device['trellix_device_id'],
            'name': device['name'],
            'serial_number': device['serial_number'],
            # ePO also lists systems whose agent never reported in: nothing is
            # installed there, so they don't use a seat.
            'has_agent': bool(device['agent_version']),
        }
        for device in map(normalize_trellix_device, raw_devices)
    ]


# key doubles as the prefix a licence's software name must start with.
SOURCES = {
    'suremdm': {
        'label': 'SureMDM',
        'model': SureMDMConnection,
        'credentials': ('username', 'password', 'api_key'),
        'fetch': _fetch_suremdm,
    },
    'trellix': {
        'label': 'Trellix',
        'model': TrellixConnection,
        'credentials': ('client_id', 'client_secret', 'api_key'),
        'fetch': _fetch_trellix,
    },
}


def _normalize(value):
    return ''.join(ch for ch in str(value or '').lower() if ch.isalnum())


def _identifier_variants(value):
    """Lookup keys for a tag/serial, tolerating O/0 mix-ups. 'N/A' is not an identifier."""
    normalized = _normalize(value)
    if not normalized or normalized == 'na':
        return set()
    return {normalized, normalized.replace('o', '0'), normalized.replace('0', 'o')}


def license_source(license_obj):
    """The SOURCES key whose devices consume this licence, or None."""
    name = _normalize(license_obj.software_name)
    return next((key for key in SOURCES if name.startswith(key)), None)


def _active_connection(source):
    connection = SOURCES[source]['model'].objects.order_by('-updated_at').first()
    return connection if connection and connection.is_active else None


def store_device_snapshot(connection, snapshot):
    # .update() leaves updated_at alone: it decides which connection is current.
    type(connection).objects.filter(pk=connection.pk).update(
        device_snapshot=snapshot, device_snapshot_at=timezone.now(),
    )


def _refresh_source(source):
    connection = _active_connection(source)
    if not connection or not all(getattr(connection, field) for field in SOURCES[source]['credentials']):
        return
    taken_at = connection.device_snapshot_at
    if taken_at and timezone.now() - taken_at < SNAPSHOT_MAX_AGE:
        return
    failed_key = f'device-seat-refresh-failed-{source}'
    if cache.get(failed_key):
        return
    snapshot = SOURCES[source]['fetch'](connection)
    if not snapshot:
        # An empty list is far likelier a bad response than a fleet that
        # vanished, so keep the last good snapshot.
        cache.set(failed_key, True, REFRESH_RETRY_SECONDS)
        return
    store_device_snapshot(connection, snapshot)


def refresh_device_snapshots():
    """Re-read stale device lists for the licences on record. Never raises on API failure."""
    licenses = SoftwareLicense.objects.only('id', 'software_name')
    for source in {license_source(item) for item in licenses} - {None}:
        _refresh_source(source)


def _asset_finder():
    by_asset_tag, by_serial = {}, {}
    # Records created by the vendor syncs mirror the device lists themselves;
    # they say nothing about what is in the asset register.
    synced = (
        Q(vendor__in=('SureMDM', 'Trellix'))
        | Q(asset_id__startswith='SUREMDM-')
        | Q(asset_id__startswith='TRELLIX-')
    )
    for asset in Asset.objects.exclude(synced).only('id', 'asset_id', 'serial_number', 'status'):
        for key in _identifier_variants(asset.asset_id):
            by_asset_tag.setdefault(key, asset)
        for key in _identifier_variants(asset.serial_number):
            by_serial.setdefault(key, asset)

    def find(device):
        identifiers = [
            key
            for value in (device['serial_number'], device['name'])
            for key in _identifier_variants(value)
        ]
        # Asset tags are unique; serials are not always, so they come second.
        for index in (by_asset_tag, by_serial):
            for key in identifiers:
                if key in index:
                    return index[key]
        return None

    return find


def _source_usage(source, find_asset):
    connection = _active_connection(source)
    if connection is None or connection.device_snapshot_at is None:
        return None

    enrolled = [device for device in connection.device_snapshot if device.get('has_agent', True)]
    counts = {'issued': 0, 'not_issued': 0, 'not_in_register': 0, 'duplicate': 0}
    seen = set()
    for device in enrolled:
        asset = find_asset(device)
        if asset is not None:
            identity = ('asset', asset.pk)
        elif _identifier_variants(device['serial_number']):
            identity = ('serial', _normalize(device['serial_number']))
        else:
            identity = ('device', device['id'])

        if identity in seen:
            # Same machine enrolled again (e.g. after a rebuild): still a seat.
            counts['duplicate'] += 1
            continue
        seen.add(identity)
        if asset is None:
            counts['not_in_register'] += 1
        else:
            counts['issued' if asset.status == 'assigned' else 'not_issued'] += 1

    return {
        'source': SOURCES[source]['label'],
        'used': len(enrolled),
        **counts,
        # Listed by the vendor but not using a seat, so not part of `used`.
        'no_agent': len(connection.device_snapshot) - len(enrolled),
        'synced_at': connection.device_snapshot_at,
    }


def device_usage_for(licenses):
    """
    {source: usage} for the device-based licences given. Each usage splits
    `used` into categories that add up to it, or is None when no device list
    has been read yet. Database only.
    """
    sources = {license_source(license_obj) for license_obj in licenses} - {None}
    if not sources:
        return {}
    find_asset = _asset_finder()
    return {source: _source_usage(source, find_asset) for source in sources}


def license_seats(license_obj, device_usage):
    """(used, available, device breakdown or None) for one licence."""
    usage = device_usage.get(license_source(license_obj))
    if usage:
        return usage['used'], max(license_obj.total_seats - usage['used'], 0), usage
    if license_obj.is_unlimited:
        return (
            license_obj.allocations.filter(status='active').count(),
            license_obj.available_seats,
            None,
        )
    return license_obj.total_seats - license_obj.available_seats, license_obj.available_seats, None


def seat_totals(licenses, device_usage):
    """Seat totals across the licences that have a cap (0 seats = cap not entered yet)."""
    totals = {'total_seats': 0, 'used_seats': 0, 'available_seats': 0}
    for license_obj in licenses:
        if license_obj.is_unlimited or license_obj.total_seats == 0:
            continue
        used, available, _ = license_seats(license_obj, device_usage)
        totals['total_seats'] += license_obj.total_seats
        totals['used_seats'] += used
        totals['available_seats'] += available
    return totals
