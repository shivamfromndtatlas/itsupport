"""Shift-time inactivity tracking from SureMDM.

"Inactive" means the employee's SureMDM-managed device is offline, i.e.
asleep, shut down or off the network. SureMDM does not report keyboard or
mouse idle time, so this is the closest signal it offers.

Sources:
* Device list (one call): live ``ConnectionStatus`` (Online/Offline) and
  ``LastTimeStamp`` (last contact) per device.
* Device activity log (one call per device): ``Message`` '1' = came online,
  '0' = went offline, '2' = periodic check-in (only an online device can
  check in, so it also counts as online).

Employees are matched to devices through their active asset allocations
(asset serial number / asset ID against the SureMDM device's serial number,
name or system tag). An employee counts as active while any of their devices
is online. Tracking only happens inside the employee's shift window; shift
times are stored in IST.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

IST = ZoneInfo('Asia/Kolkata')

EVENT_OFFLINE = '0'
EVENT_ONLINE = '1'
EVENT_CHECKIN = '2'

# How far before the window start to read the log, to learn the device's
# state at the start of the shift. Online devices check in every ~3 hours.
LOG_LOOKBACK = timedelta(hours=24)

LAST_RUN_CACHE_KEY = 'shift_inactivity:last_run'
_check_lock = threading.Lock()


def inactivity_threshold():
    return timedelta(minutes=getattr(settings, 'SHIFT_INACTIVITY_MINUTES', 30))


def check_interval():
    return timedelta(minutes=getattr(settings, 'SHIFT_INACTIVITY_CHECK_MINUTES', 5))


# --- Shift windows ---------------------------------------------------------

def shift_window_for_date(shift, day):
    """The occurrence of `shift` that starts on IST date `day`, as aware datetimes."""
    start = datetime.combine(day, shift.start_time_ist, tzinfo=IST)
    end_day = day if shift.end_time_ist > shift.start_time_ist else day + timedelta(days=1)
    end = datetime.combine(end_day, shift.end_time_ist, tzinfo=IST)
    return start, end


def shift_window_at(shift, moment):
    """The occurrence of `shift` that contains `moment`, or None when off shift."""
    today = moment.astimezone(IST).date()
    for day in (today, today - timedelta(days=1)):
        start, end = shift_window_for_date(shift, day)
        if start <= moment < end:
            return start, end
    return None


# --- Devices ----------------------------------------------------------------

def _norm(value):
    return str(value or '').strip().lower()


def load_devices(client):
    """Every SureMDM device, normalised, with a live `online` flag."""
    from .views import normalize_device, parse_device_timestamp

    devices = []
    for raw in client.list_devices(limit=1000):
        if not isinstance(raw, dict):
            continue
        device = normalize_device(raw)
        device.pop('raw', None)
        device['online'] = _norm(raw.get('ConnectionStatus')) == 'online'
        device['last_seen_at'] = parse_device_timestamp(device.get('last_seen'))
        devices.append(device)
    return devices


def device_index(devices):
    index = {}
    for device in devices:
        for value in (device.get('serial_number'), device.get('name'), device.get('system_tag')):
            key = _norm(value)
            if key and key not in ('n/a', 'none'):
                index.setdefault(key, device)
    return index


def employee_devices(employee, index):
    """SureMDM devices behind the employee's active asset allocations."""
    found = {}
    for allocation in employee.asset_allocations.all():
        asset = allocation.asset
        if allocation.status != 'active' or asset is None:
            continue
        attrs = asset.attribute_values if isinstance(asset.attribute_values, dict) else {}
        for value in (
            asset.serial_number,
            asset.asset_id,
            attrs.get('Device ID'),
            attrs.get('Asset ID'),
            attrs.get('device_name'),
            attrs.get('DeviceName'),
        ):
            device = index.get(_norm(value))
            if device:
                found[device['suremdm_device_id']] = device
                break
    return list(found.values())


# --- Device log -> offline periods -----------------------------------------

def parse_log_events(rows):
    """[(time, is_online)] sorted by time, from SureMDM device-log rows."""
    from .views import parse_device_timestamp

    events = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        message = str(row.get('Message') or '').strip()
        if message not in (EVENT_OFFLINE, EVENT_ONLINE, EVENT_CHECKIN):
            continue
        event_time = parse_device_timestamp(row.get('Time'))
        if event_time:
            events.append((event_time, message != EVENT_OFFLINE))
    events.sort(key=lambda event: event[0])
    return events


def offline_periods(events, window_start, window_end):
    """Offline stretches of one device inside [window_start, window_end).

    The state at window_start comes from the last event before it. With no
    earlier event, a first in-window "went offline" means it was online
    before; anything else means offline.
    """
    before = [event for event in events if event[0] < window_start]
    inside = [event for event in events if window_start <= event[0] < window_end]
    if before:
        online = before[-1][1]
    else:
        online = bool(inside) and inside[0][1] is False

    periods = []
    offline_from = None if online else window_start
    for event_time, is_online in inside:
        if is_online and offline_from is not None:
            if event_time > offline_from:
                periods.append((offline_from, event_time))
            offline_from = None
        elif not is_online and offline_from is None:
            offline_from = event_time
    if offline_from is not None and window_end > offline_from:
        periods.append((offline_from, window_end))
    return periods


def intersect_periods(period_lists):
    """Times covered by every list: when all of an employee's devices were offline."""
    if not period_lists:
        return []
    result = period_lists[0]
    for other in period_lists[1:]:
        merged = []
        for a_start, a_end in result:
            for b_start, b_end in other:
                start, end = max(a_start, b_start), min(a_end, b_end)
                if end > start:
                    merged.append((start, end))
        result = sorted(merged)
    return result


def fetch_device_events(client, device_id, window_start, window_end):
    from .suremdm import SureMDMError
    from .views import format_suremdm_datetime

    try:
        rows = client.device_log(
            device_id,
            format_suremdm_datetime(window_start - LOG_LOOKBACK),
            format_suremdm_datetime(window_end),
        )
    except SureMDMError as exc:
        logger.warning('SureMDM device log for %s failed: %s', device_id, exc)
        return None
    return parse_log_events(rows)


def employee_offline_periods(device_events, window_start, window_end):
    """device_events: list of event lists, one per device (None = log unavailable)."""
    lists = [
        offline_periods(events, window_start, window_end)
        for events in device_events
        if events is not None
    ]
    if not lists:
        return None
    return intersect_periods(lists)


# --- Live check / alerts ----------------------------------------------------

def get_configured_client():
    from .views import get_client, get_connection

    connection = get_connection()
    if not connection or not connection.base_url or not connection.api_key:
        return None
    return get_client(connection)


def _offline_since(client, devices, window_start, now):
    """When the last of these (all offline) devices went offline, clamped to the shift start."""
    since_values = []
    for device in devices:
        events = fetch_device_events(client, device['suremdm_device_id'], window_start, now)
        since = None
        if events is not None:
            periods = offline_periods(events, window_start, now)
            if periods and periods[-1][1] >= now:
                since = periods[-1][0]
        if since is None:
            # Log has not caught up with the live status: fall back to last contact.
            last_seen = device.get('last_seen_at')
            since = last_seen if last_seen and last_seen <= now else now
        since_values.append(max(since, window_start))
    return max(since_values)


def _resolve(alert, resolved_at, resolution):
    alert.resolved_at = resolved_at
    alert.resolution = resolution
    alert.save(update_fields=['resolved_at', 'resolution'])


def run_inactivity_check(now=None, client=None):
    """Open, update and resolve ShiftInactivityAlerts. Returns a summary dict."""
    from apps.employees.models import Employee

    from .models import ShiftInactivityAlert
    from .suremdm import SureMDMError

    now = now or timezone.now()
    threshold = inactivity_threshold()
    summary = {'checked_at': now, 'on_shift': 0, 'tracked': 0, 'opened': 0, 'resolved': 0, 'error': ''}

    employees = list(
        Employee.objects.filter(shift__isnull=False, status='active')
        .select_related('shift')
        .prefetch_related('asset_allocations__asset')
    )
    on_shift = []
    for employee in employees:
        window = shift_window_at(employee.shift, now)
        if window:
            on_shift.append((employee, window))
    summary['on_shift'] = len(on_shift)

    tracked_ids = set()
    if on_shift:
        client = client or get_configured_client()
        if client is None:
            summary['error'] = 'SureMDM is not configured.'
            return summary
        try:
            index = device_index(load_devices(client))
        except SureMDMError as exc:
            summary['error'] = str(exc)
            return summary

        for employee, (window_start, window_end) in on_shift:
            devices = employee_devices(employee, index)
            if not devices:
                continue
            tracked_ids.add(employee.id)
            online = any(device['online'] for device in devices)
            # SureMDM calls happen before taking the row lock.
            since = None if online else _offline_since(client, devices, window_start, now)
            with transaction.atomic():
                open_alert = (
                    ShiftInactivityAlert.objects.select_for_update()
                    .filter(employee=employee, resolved_at__isnull=True)
                    .first()
                )
                if online:
                    if open_alert:
                        _resolve(open_alert, now, ShiftInactivityAlert.RESOLVED_BACK_ONLINE)
                        summary['resolved'] += 1
                    continue

                if open_alert and abs(open_alert.inactive_since - since) > timedelta(minutes=1):
                    # The device came back and went offline again between checks.
                    resolved_at = since if since > open_alert.inactive_since else now
                    _resolve(open_alert, resolved_at, ShiftInactivityAlert.RESOLVED_BACK_ONLINE)
                    summary['resolved'] += 1
                    open_alert = None
                if open_alert is None and now - since >= threshold:
                    ShiftInactivityAlert.objects.create(
                        employee=employee,
                        shift_name=employee.shift.name,
                        shift_start=window_start,
                        shift_end=window_end,
                        device_names=', '.join(filter(None, (d['name'] for d in devices)))[:500],
                        inactive_since=since,
                    )
                    summary['opened'] += 1
        summary['tracked'] = len(tracked_ids)

    # Open alerts for anyone no longer on shift (or no longer tracked) are closed.
    for alert in ShiftInactivityAlert.objects.filter(resolved_at__isnull=True).exclude(employee_id__in=tracked_ids):
        if alert.shift_end <= now:
            _resolve(alert, alert.shift_end, ShiftInactivityAlert.RESOLVED_SHIFT_ENDED)
        else:
            _resolve(alert, now, ShiftInactivityAlert.RESOLVED_NO_LONGER_TRACKED)
        summary['resolved'] += 1

    cache.set(LAST_RUN_CACHE_KEY, now, None)
    return summary


def last_check_time():
    return cache.get(LAST_RUN_CACHE_KEY)


def trigger_check_if_due():
    """Start a background check when the last one is older than the check interval."""
    last = last_check_time()
    if last and timezone.now() - last < check_interval():
        return False
    if not _check_lock.acquire(blocking=False):
        return False
    # Mark it now so concurrent requests do not queue more runs.
    cache.set(LAST_RUN_CACHE_KEY, timezone.now(), None)
    threading.Thread(target=_run_check_in_thread, name='shift-inactivity-check', daemon=True).start()
    return True


def _run_check_in_thread():
    close_old_connections()
    try:
        run_inactivity_check()
    except Exception:  # noqa: BLE001 - a background run must never take the process down
        logger.exception('Shift inactivity check failed')
    finally:
        _check_lock.release()
        close_old_connections()


# --- Report -----------------------------------------------------------------

def _minutes(delta):
    return round(delta.total_seconds() / 60, 1)


def shift_activity_report(day, client, now=None):
    """Per-employee activity for the shift occurrence starting on IST date `day`."""
    from apps.employees.models import Employee

    now = now or timezone.now()
    threshold = inactivity_threshold()
    employees = list(
        Employee.objects.filter(shift__isnull=False, status='active')
        .select_related('shift')
        .prefetch_related('asset_allocations__asset')
        .order_by('full_name')
    )
    index = device_index(load_devices(client))

    plans = []
    for employee in employees:
        window_start, window_end = shift_window_for_date(employee.shift, day)
        devices = employee_devices(employee, index)
        plans.append((employee, window_start, window_end, devices))

    jobs = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for employee, window_start, window_end, devices in plans:
            effective_end = min(window_end, now)
            if window_start >= now:
                continue
            for device in devices:
                jobs[(employee.id, device['suremdm_device_id'])] = pool.submit(
                    fetch_device_events, client, device['suremdm_device_id'], window_start, effective_end
                )
    events_by_key = {key: future.result() for key, future in jobs.items()}

    rows = []
    for employee, window_start, window_end, devices in plans:
        effective_end = min(window_end, now)
        row = {
            'employee': {
                'id': employee.id,
                'employee_id': employee.display_employee_id,
                'full_name': employee.full_name,
            },
            'shift': {
                'id': employee.shift.id,
                'name': employee.shift.name,
                'start_time_ist': employee.shift.start_time_ist.strftime('%H:%M'),
                'end_time_ist': employee.shift.end_time_ist.strftime('%H:%M'),
            },
            'window_start': window_start.isoformat(),
            'window_end': window_end.isoformat(),
            'devices': [
                {'name': d['name'], 'serial_number': d['serial_number'], 'online': d['online']}
                for d in devices
            ],
            'status': '',
            'inactive_since': None,
            'tracked_minutes': 0,
            'online_minutes': 0,
            'offline_minutes': 0,
            'inactive_periods': [],
        }
        rows.append(row)

        if not devices:
            row['status'] = 'no_device'
            continue
        if window_start >= now:
            row['status'] = 'upcoming'
            continue

        periods = employee_offline_periods(
            [events_by_key.get((employee.id, d['suremdm_device_id'])) for d in devices],
            window_start,
            effective_end,
        )
        if periods is None:
            row['status'] = 'log_unavailable'
            continue

        in_shift_now = window_start <= now < window_end
        online_now = any(d['online'] for d in devices)
        if in_shift_now and online_now and periods and periods[-1][1] >= effective_end:
            # Live status is online; the log just has not recorded the reconnect yet.
            periods = periods[:-1]

        tracked = effective_end - window_start
        offline = sum((end - start for start, end in periods), timedelta())
        row['tracked_minutes'] = _minutes(tracked)
        row['offline_minutes'] = _minutes(offline)
        row['online_minutes'] = _minutes(tracked - offline)
        row['inactive_periods'] = [
            {
                'start': start.astimezone(IST).isoformat(),
                'end': end.astimezone(IST).isoformat(),
                'minutes': _minutes(end - start),
                'ongoing': in_shift_now and end >= effective_end,
            }
            for start, end in periods
            if end - start >= threshold
        ]

        if in_shift_now:
            ongoing = periods and periods[-1][1] >= effective_end
            if ongoing and effective_end - periods[-1][0] >= threshold:
                row['status'] = 'inactive'
                row['inactive_since'] = periods[-1][0].astimezone(IST).isoformat()
            elif ongoing:
                row['status'] = 'offline'
                row['inactive_since'] = periods[-1][0].astimezone(IST).isoformat()
            else:
                row['status'] = 'active'
        else:
            row['status'] = 'completed'

    return rows
