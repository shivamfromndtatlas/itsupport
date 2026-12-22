"""
Warranty look-up across every device in the asset register.

- ``warranty_rows()`` builds one row per device (laptops, screens, phones...)
  with its current warranty plan and end date, from the best source available:
  a value typed in by hand, then the Dell / Lenovo lookup, then the asset
  record's own ``warranty_expiry``.
- ``sync_all_warranties()`` refreshes the Dell / Lenovo lookups for every
  supported asset. Dell is asked in batches through the TechDirect API (one
  call per 100 service tags); Lenovo has no API here, so its support site is
  read one serial at a time and failures are left for manual entry.
- ``start_background_sync()`` runs that sync on a worker thread and keeps its
  progress in the cache, so the page can start it and poll for progress.
"""
import re
import threading
import time
from datetime import date, timedelta

from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone

from .vendor_support import (
    UNSUPPORTED_ASSET_TYPE_KEYWORDS,
    VendorSupportError,
    _dell_pick_asset,
    _dell_warranty_from_entitlements,
    _parse_date,
    asset_supports_vendor_lookup,
    detect_manufacturer,
    fetch_lenovo_support,
    record_lookup_failure,
    refresh_asset_support_info,
    resolve_service_tag,
)

# Asset types listed on the Warranty Look-up page. Bags, headsets, mice and
# other accessories carry no warranty worth tracking.
DEVICE_TYPE_KEYWORDS = (
    'laptop', 'notebook', 'monitor', 'display', 'screen', 'phone', 'mobile',
    'tablet', 'desktop', 'computer', 'workstation', 'printer', 'server',
)
DELL_BATCH_SIZE = 100
EXPIRING_SOON_DAYS = 90
LENOVO_PAUSE_SECONDS = 1.0

SYNC_STATUS_KEY = 'warranty-sync-status'
SYNC_LOCK = threading.Lock()


def is_warranty_device(asset):
    words = re.findall(r'[a-z0-9]+', str(getattr(asset.asset_type, 'name', '') or '').lower())
    if any(word in UNSUPPORTED_ASSET_TYPE_KEYWORDS for word in words):
        return False
    name = ''.join(words)
    return any(keyword in name for keyword in DEVICE_TYPE_KEYWORDS)


def _attribute_names():
    from .models import AssetAttribute

    return {str(attr.id): attr.name for attr in AssetAttribute.objects.all()}


def _named_attributes(asset, names):
    values = {}
    for key, value in (asset.attribute_values or {}).items():
        values[names.get(str(key), str(key))] = value
    return values


def effective_warranty(asset, info):
    """(plan, end_date, source) from the best source available for this asset."""
    fetched = (info.warranty or {}) if info and info.fetch_status == 'success' else {}
    fetched_end = _parse_date(fetched.get('end_date'))
    plan, end, source = '', None, ''
    if info and (info.manual_plan or info.manual_end_date):
        plan = info.manual_plan or fetched.get('plan', '')
        end = info.manual_end_date or fetched_end
        source = 'manual'
    elif fetched.get('plan') or fetched_end:
        plan, end = fetched.get('plan', ''), fetched_end
        source = info.manufacturer or 'vendor'
    elif asset.warranty_expiry:
        end, source = asset.warranty_expiry, 'asset_record'
    return plan, end, source


def warranty_state(end, today=None):
    today = today or timezone.localdate()
    if end is None:
        return 'unknown'
    if end < today:
        return 'expired'
    if end <= today + timedelta(days=EXPIRING_SOON_DAYS):
        return 'expiring'
    return 'active'


def warranty_rows():
    from apps.allocation.models import AssetAllocation

    from .models import Asset

    names = _attribute_names()
    holders = {
        allocation.asset_id: allocation.employee.full_name
        for allocation in AssetAllocation.objects.filter(status='active').select_related('employee')
    }
    today = timezone.localdate()
    rows = []
    assets = Asset.objects.select_related('asset_type', 'support_info').order_by('asset_type__name', 'asset_id')
    for asset in assets:
        if not is_warranty_device(asset):
            continue
        info = getattr(asset, 'support_info', None)
        attrs = _named_attributes(asset, names)
        manufacturer = (info.manufacturer if info and info.manufacturer else detect_manufacturer(asset))
        brand = attrs.get('Brand') or asset.vendor or (manufacturer.title() if manufacturer else '')
        plan, end, source = effective_warranty(asset, info)
        supported = asset_supports_vendor_lookup(asset) and manufacturer in ('dell', 'lenovo')
        if info and info.fetch_status in ('success', 'error'):
            lookup_status = info.fetch_status
        else:
            lookup_status = 'pending' if supported else 'not_supported'
        rows.append({
            'id': asset.id,
            'asset_id': asset.asset_id,
            'asset_type': asset.asset_type.name,
            'brand': brand,
            'model': (info.product_name if info and info.product_name else '') or attrs.get('Model') or '',
            'serial_number': (info.service_tag if info and info.service_tag else '') or asset.serial_number or '',
            'status': asset.status,
            'assigned_to': holders.get(asset.id, ''),
            'warranty_plan': plan,
            'warranty_end_date': end.isoformat() if end else None,
            'days_left': (end - today).days if end else None,
            'warranty_state': warranty_state(end, today),
            'source': source,
            'lookup_supported': supported,
            'lookup_status': lookup_status,
            'lookup_error': info.fetch_error if info and info.fetch_status == 'error' else '',
            'fetched_at': info.fetched_at.isoformat() if info and info.fetched_at else None,
            'manual_plan': info.manual_plan if info else '',
            'manual_end_date': info.manual_end_date.isoformat() if info and info.manual_end_date else None,
            'source_url': info.source_url if info else '',
        })
    return rows


# ---------------------------------------------------------------------------
# Bulk sync
# ---------------------------------------------------------------------------

def _lookup_targets(only_missing):
    from .models import Asset, AssetSupportInfo

    dell, lenovo, other = [], [], []
    for asset in Asset.objects.select_related('asset_type').order_by('asset_id'):
        if not asset_supports_vendor_lookup(asset):
            continue
        info = AssetSupportInfo.objects.filter(asset=asset).first()
        if only_missing and info and info.fetch_status == 'success':
            continue
        manufacturer = detect_manufacturer(asset)
        tag = resolve_service_tag(asset, manufacturer=manufacturer) if manufacturer else ''
        if manufacturer == 'dell' and tag:
            dell.append((asset, tag))
        elif manufacturer == 'lenovo' and tag:
            lenovo.append((asset, tag))
        else:
            other.append(asset)
    return dell, lenovo, other


def _save_lookup(asset, manufacturer, tag, *, result=None, error=''):
    from .models import AssetSupportInfo

    info, _ = AssetSupportInfo.objects.get_or_create(asset=asset)
    info.manufacturer = manufacturer
    info.service_tag = tag
    if result is None:
        record_lookup_failure(info, error)
        return info
    info.fetched_at = timezone.now()
    for field in ('product_name', 'ship_date', 'source_url'):
        if result.get(field):
            setattr(info, field, result[field])
    info.warranty = result.get('warranty') or {}
    # Bulk Dell lookups skip the per-asset configuration call: keep any
    # specs fetched earlier from the asset dashboard.
    if result.get('product_specifications'):
        info.product_specifications = result['product_specifications']
    info.raw = {**(info.raw or {}), **(result.get('raw') or {})}
    info.fetch_status = 'success'
    info.fetch_error = ''
    info.save()
    return info


def _sync_dell(targets, progress):
    from apps.integrations.dell import DellError
    from apps.integrations.views import get_dell_client, get_dell_connection

    from .vendor_support import DELL_OVERVIEW_URL

    if not targets:
        return
    connection = get_dell_connection()
    if not connection or not connection.is_active or not connection.client_id or not connection.client_secret:
        for asset, tag in targets:
            _save_lookup(asset, 'dell', tag, error='The Dell TechDirect API is not set up under Integrations -> Dell Warranty.')
            progress('dell', ok=False)
        return

    for start in range(0, len(targets), DELL_BATCH_SIZE):
        batch = targets[start:start + DELL_BATCH_SIZE]
        try:
            records = get_dell_client(connection).asset_entitlements([tag for _, tag in batch])
        except DellError as exc:
            for asset, tag in batch:
                _save_lookup(asset, 'dell', tag, error=f'Dell API: {exc}')
                progress('dell', ok=False)
            continue
        for asset, tag in batch:
            record = _dell_pick_asset(
                [item for item in records if isinstance(item, dict)
                 and str(item.get('serviceTag') or item.get('ServiceTag') or '').upper() == tag],
                tag,
            )
            entitlements = (record or {}).get('entitlements') or (record or {}).get('entitlementList') or []
            if not record or record.get('invalid') or not entitlements:
                _save_lookup(asset, 'dell', tag, error=f'Dell has no warranty record for service tag {tag}.')
                progress('dell', ok=False)
                continue
            _save_lookup(asset, 'dell', tag, result={
                'product_name': str(record.get('productLineDescription') or record.get('productFamily') or '').strip(),
                'ship_date': _parse_date(record.get('shipDate')),
                'warranty': _dell_warranty_from_entitlements(entitlements),
                'source_url': DELL_OVERVIEW_URL.format(tag=tag),
                'raw': {'asset_entitlements': record},
            })
            progress('dell', ok=True)


def _sync_lenovo(targets, progress):
    for index, (asset, serial) in enumerate(targets):
        if index:
            time.sleep(LENOVO_PAUSE_SECONDS)
        try:
            result = fetch_lenovo_support(serial)
        except VendorSupportError as exc:
            _save_lookup(asset, 'lenovo', serial, error=f'{exc} You can enter the warranty by hand.')
            progress('lenovo', ok=False)
            continue
        _save_lookup(asset, 'lenovo', serial, result=result)
        progress('lenovo', ok=True)


def sync_all_warranties(only_missing=False, progress=None):
    """Refresh every supported asset's Dell / Lenovo lookup. Returns a summary dict."""
    dell, lenovo, other = _lookup_targets(only_missing)
    summary = {
        'total': len(dell) + len(lenovo) + len(other),
        'done': 0, 'succeeded': 0, 'failed': 0,
        'dell': {'total': len(dell), 'succeeded': 0, 'failed': 0},
        'lenovo': {'total': len(lenovo), 'succeeded': 0, 'failed': 0},
    }

    def step(vendor=None, ok=False):
        summary['done'] += 1
        summary['succeeded' if ok else 'failed'] += 1
        if vendor:
            summary[vendor]['succeeded' if ok else 'failed'] += 1
        if progress:
            progress(summary)

    # Unknown maker or no tag: record why, so the page can say so.
    for asset in other:
        info = refresh_asset_support_info(asset)
        step(ok=info.fetch_status == 'success')
    _sync_dell(dell, step)
    _sync_lenovo(lenovo, step)
    return summary


def sync_status():
    return cache.get(SYNC_STATUS_KEY) or {'state': 'idle'}


def start_background_sync(only_missing=False):
    """Start a sync on a worker thread unless one is already running. Returns the status."""
    if not SYNC_LOCK.acquire(blocking=False):
        return sync_status()

    started_at = timezone.now().isoformat()
    cache.set(SYNC_STATUS_KEY, {'state': 'running', 'started_at': started_at, 'done': 0, 'total': None}, None)

    def publish(summary, state='running'):
        cache.set(SYNC_STATUS_KEY, {'state': state, 'started_at': started_at, **summary}, None)

    def run():
        try:
            summary = sync_all_warranties(only_missing=only_missing, progress=publish)
            publish({**summary, 'finished_at': timezone.now().isoformat()}, state='finished')
        except Exception as exc:  # keep the page from polling a sync that died
            cache.set(SYNC_STATUS_KEY, {'state': 'failed', 'started_at': started_at, 'error': str(exc)}, None)
        finally:
            close_old_connections()
            SYNC_LOCK.release()

    threading.Thread(target=run, name='warranty-sync', daemon=True).start()
    return sync_status()


def set_manual_warranty(asset, plan, end_date, user):
    from .models import AssetSupportInfo

    info, _ = AssetSupportInfo.objects.get_or_create(asset=asset)
    info.manual_plan = (plan or '').strip()
    info.manual_end_date = end_date if isinstance(end_date, date) or end_date is None else _parse_date(end_date)
    info.manual_updated_by = user if getattr(user, 'is_authenticated', False) else None
    info.manual_updated_at = timezone.now()
    info.save()
    return info
