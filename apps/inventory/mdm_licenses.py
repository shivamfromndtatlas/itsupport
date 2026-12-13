"""
Licence details read from the vendor consoles the portal is connected to.

- SureMDM: seats, dates, type and status come from GET /api/license.
- Trellix: ePO SaaS has no licence/entitlement API (every such route is 403 and
  none is documented), so only seat usage and who holds each device are read,
  from the device list (see device_seats.py). Seat cap and expiry are entered
  in the portal.

A licence whose software name starts with the source name ("SureMDM",
"Trellix") is kept in step with it. Every field stays editable in the portal: a
field changed by hand to something other than the vendor value is recorded as
a manual override and the sync leaves it alone from then on. Setting it back to
the vendor value hands it back to the sync.

The MDM values last read live in attribute_values['mdm_sync'] and the
overridden field names in attribute_values['mdm_overrides'].
"""
from datetime import datetime

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .device_seats import _active_connection, license_source
from .models import SoftwareLicense

SYNC_KEY = 'mdm_sync'
OVERRIDES_KEY = 'mdm_overrides'
SYNCED_FIELDS = ('total_seats', 'expiry_date', 'purchase_date', 'license_type', 'status')
# list() syncs at most this often; the "Sync from MDM" button always syncs.
SYNC_INTERVAL_SECONDS = 600
RETRY_AFTER_FAILURE_SECONDS = 120


class MDMLicenseError(RuntimeError):
    pass


def _parse_date(value):
    """SureMDM dates look like '12/16/2026 00:00:00' (month first)."""
    text = str(value or '').strip()
    for fmt in ('%m/%d/%Y %H:%M:%S', '%m/%d/%Y', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_suremdm_license(data):
    """
    Turn SureMDM's licence response into portal field values. Device licences
    are what enrolled devices use; several of them (e.g. a top-up) are added up.
    """
    rows = data.get('licensedetails') if isinstance(data, dict) else None
    rows = [row for row in (rows or []) if isinstance(row, dict)]
    device_rows = [row for row in rows if str(row.get('ProductType', 'Device')).lower() == 'device'] or rows
    if not device_rows:
        raise MDMLicenseError('SureMDM returned no licence details.')

    today = timezone.localdate()
    current = [row for row in device_rows if (_parse_date(row.get('ExpiryDate')) or today) >= today] or device_rows
    seats = sum(_to_int(row.get('DeviceCount')) or 0 for row in current)
    expiries = [d for d in (_parse_date(row.get('ExpiryDate')) for row in current) if d]
    purchases = [d for d in (_parse_date(row.get('Purchased')) for row in current) if d]
    expiry = max(expiries) if expiries else None
    is_trial = all(str(row.get('IsTrial', '0')) == '1' for row in current)
    vendor_status = ', '.join(sorted({str(row.get('LicenseStatus') or '').strip() for row in current} - {''}))

    if expiry and expiry < today:
        status = 'expired'
    elif 'expire' in vendor_status.lower():
        status = 'expired'
    elif 'licensed' in vendor_status.lower() or 'active' in vendor_status.lower() or not vendor_status:
        status = 'active'
    else:
        status = None  # unknown wording: leave the portal's status alone

    values = {
        'total_seats': seats if seats > 0 else None,
        'expiry_date': expiry.isoformat() if expiry else None,
        'purchase_date': max(purchases).isoformat() if purchases else None,
        'license_type': 'trial' if is_trial else 'subscription',
        'status': status,
    }
    return {
        'values': {field: value for field, value in values.items() if value is not None},
        'license_ids': [str(row.get('LicenseID')) for row in current if row.get('LicenseID')],
        'vendor_status': vendor_status,
    }


def _fetch_suremdm(connection):
    from apps.integrations.suremdm import SureMDMError
    from apps.integrations.views import get_client

    try:
        _, data = get_client(connection).get('license')
    except SureMDMError as exc:
        raise MDMLicenseError(str(exc)) from exc
    return parse_suremdm_license(data)


def _fetch_trellix(connection):
    """Trellix reports no licence details; seat usage comes from its device list."""
    return {'values': {}, 'license_ids': [], 'vendor_status': ''}


FETCHERS = {
    'suremdm': ('SureMDM', _fetch_suremdm),
    'trellix': ('Trellix', _fetch_trellix),
}
# Sources whose API reports licence seats and dates (the rest only seat usage).
LICENCE_API_SOURCES = {'suremdm'}
# Used when a sync creates the licence record for a connected source.
NEW_RECORD_DEFAULTS = {
    'suremdm': {'software_name': 'SureMDM', 'vendor': '42Gears'},
    'trellix': {'software_name': 'Trellix', 'vendor': 'Trellix'},
}


def _python_value(field, value):
    if value in (None, ''):
        return None
    if field in ('expiry_date', 'purchase_date'):
        return _parse_date(value) if not hasattr(value, 'isoformat') else value
    if field == 'total_seats':
        return _to_int(value)
    return value


def _same(field, a, b):
    return _python_value(field, a) == _python_value(field, b)


def mdm_values(license_obj):
    return ((license_obj.attribute_values or {}).get(SYNC_KEY) or {}).get('values') or {}


def overrides(license_obj):
    return list((license_obj.attribute_values or {}).get(OVERRIDES_KEY) or [])


def record_manual_edits(license_obj, previous, validated_data):
    """
    Called when a person saves the licence. A synced field set to something
    other than the MDM value becomes a manual override; set back to the MDM
    value, it is synced again.
    """
    synced = mdm_values(license_obj)
    if not synced:
        return
    current = set(overrides(license_obj))
    for field in SYNCED_FIELDS:
        if field not in validated_data or field not in synced:
            continue
        new = validated_data[field]
        if _same(field, new, synced[field]):
            current.discard(field)
        elif not _same(field, new, previous.get(field)):
            current.add(field)
    license_obj.attribute_values = {**(license_obj.attribute_values or {}), OVERRIDES_KEY: sorted(current)}


def apply_mdm_license(license_obj, label, result):
    """Write MDM values into one licence, skipping its manual overrides. Returns changed field names."""
    skip = set(overrides(license_obj))
    changed = []
    for field, value in result['values'].items():
        if field in skip:
            continue
        new = _python_value(field, value)
        if not _same(field, getattr(license_obj, field), new):
            setattr(license_obj, field, new)
            changed.append(field)

    if 'total_seats' in changed and not license_obj.is_unlimited:
        active = license_obj.allocations.filter(status='active').count()
        license_obj.available_seats = max(license_obj.total_seats - active, 0)

    license_obj.attribute_values = {
        **(license_obj.attribute_values or {}),
        SYNC_KEY: {
            'source': label,
            'licence_api': bool(result['values']),
            'synced_at': timezone.now().isoformat(),
            'values': result['values'],
            'license_ids': result['license_ids'],
            'vendor_status': result['vendor_status'],
        },
    }
    license_obj.save()
    return changed


def _create_missing_records(by_source):
    """Add a licence record for each connected source that has none yet."""
    from apps.organisations.models import Organisation

    created = []
    for source, defaults in NEW_RECORD_DEFAULTS.items():
        if source in by_source or _active_connection(source) is None:
            continue
        license_obj = SoftwareLicense.objects.create(
            **defaults,
            license_type='subscription',
            # 0 = seat cap not known yet; the portal asks for it.
            total_seats=0,
            available_seats=0,
            notes=(
                '' if source in LICENCE_API_SOURCES else
                f'{defaults["software_name"]} does not report licence seats or expiry through its API: '
                'enter the purchased seat count and expiry date here. Seat usage is read from its device list.'
            ),
        )
        license_obj.organisations.set(Organisation.objects.all())
        by_source[source] = [license_obj.pk]
        created.append(license_obj.pk)
    return created


def sync_mdm_licenses(force=False):
    """
    Sync every vendor-backed licence on record. Without force, runs at most
    every SYNC_INTERVAL_SECONDS and never raises. With force (the "Sync
    licences" button) it also creates the record for a connected source that
    has none. Returns a list of per-licence results.
    """
    by_source = {}
    for license_obj in SoftwareLicense.objects.all():
        source = license_source(license_obj)
        if source in FETCHERS:
            by_source.setdefault(source, []).append(license_obj.pk)
    created = _create_missing_records(by_source) if force else []

    results = []
    for source, license_ids in by_source.items():
        label, fetch = FETCHERS[source]
        throttle_key = f'mdm-license-sync-{source}'
        if not force and cache.get(throttle_key):
            continue
        connection = _active_connection(source)
        if connection is None:
            results.append({'source': label, 'error': f'No active {label} connection is configured.'})
            continue
        try:
            result = fetch(connection)
        except MDMLicenseError as exc:
            cache.set(throttle_key, True, RETRY_AFTER_FAILURE_SECONDS)
            if force:
                results.append({'source': label, 'error': str(exc)})
            continue
        cache.set(throttle_key, True, SYNC_INTERVAL_SECONDS)
        for pk in license_ids:
            with transaction.atomic():
                license_obj = SoftwareLicense.objects.select_for_update().get(pk=pk)
                changed = apply_mdm_license(license_obj, label, result)
            results.append({
                'source': label,
                'license_id': pk,
                'software_name': license_obj.software_name,
                'created': pk in created,
                'licence_api': source in LICENCE_API_SOURCES,
                'changed': changed,
                'skipped_overrides': overrides(license_obj),
            })
    return results


def sync_summary(license_obj):
    """What the API shows about a licence's vendor sync, or None if it isn't synced."""
    sync = (license_obj.attribute_values or {}).get(SYNC_KEY)
    if not sync:
        return None
    return {
        'source': sync.get('source'),
        'synced_at': sync.get('synced_at'),
        # False: the vendor reports seat usage only; seat cap and dates are manual.
        'licence_api': sync.get('licence_api', bool(sync.get('values'))),
        'values': sync.get('values') or {},
        'vendor_status': sync.get('vendor_status') or '',
        'overrides': overrides(license_obj),
    }
