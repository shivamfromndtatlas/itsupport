"""Shift-time inactivity tracking from SureMDM and the laptop idle reporter.

"Inactive" means one of two things:
* offline: the employee's SureMDM-managed device is asleep, shut down or off
  the network (from SureMDM), or
* idle: the device is online but its keyboard and mouse have not been used.
  SureMDM does not report this; laptops running the idle reporter script
  (scripts/suremdm/Install-IdleReporter.ps1) post it to the portal as
  DeviceIdleReport rows. Devices without the reporter are only tracked for
  offline time.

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
times are stored in IST. A shift occurrence is only tracked when the IST day it
starts on is one of the employee's ``shift_weekdays`` (Mon-Fri by default), so
an overnight Friday shift is tracked into Saturday morning but a Saturday one
is not, unless Saturday is chosen.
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

# The idle reporter posts every ~5 minutes; a reading newer than this tells us
# the device's current idle state.
IDLE_READING_FRESH = timedelta(minutes=12)
# Readings taken this long after a window still say how it ended.
IDLE_READING_LOOKAHEAD = timedelta(hours=1)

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


def shift_window_at(shift, moment, weekdays=None):
    """The occurrence of `shift` that contains `moment`, or None when off shift.

    With `weekdays` (Monday=0), only occurrences starting on those days count.
    """
    today = moment.astimezone(IST).date()
    for day in (today, today - timedelta(days=1)):
        if weekdays is not None and day.weekday() not in weekdays:
            continue
        start, end = shift_window_for_date(shift, day)
        if start <= moment < end:
            return start, end
    return None


def employee_weekdays(employee):
    from apps.employees.models import DEFAULT_SHIFT_WEEKDAYS

    weekdays = employee.shift_weekdays
    return weekdays if isinstance(weekdays, list) else DEFAULT_SHIFT_WEEKDAYS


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


def union_periods(periods):
    """Sorted, merged periods: the time covered by any of them."""
    merged = []
    for start, end in sorted(p for p in periods if p[1] > p[0]):
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def subtract_periods(periods, removals):
    """Parts of `periods` not covered by `removals` (both lists of (start, end))."""
    result = []
    removals = union_periods(removals)
    for start, end in union_periods(periods):
        cursor = start
        for r_start, r_end in removals:
            if r_end <= cursor or r_start >= end:
                continue
            if r_start > cursor:
                result.append((cursor, r_start))
            cursor = max(cursor, r_end)
        if cursor < end:
            result.append((cursor, end))
    return result


def _total(periods):
    return sum((end - start for start, end in periods), timedelta())


# --- Keyboard/mouse idle readings -------------------------------------------

def _reading_keys(device):
    return _norm(device.get('serial_number')), _norm(device.get('name'))


def load_idle_readings(devices, start, end):
    """{suremdm_device_id: [DeviceIdleReport]} for readings that touch [start, end)."""
    from django.db.models import Q

    from .models import DeviceIdleReport

    by_serial, by_name = {}, {}
    for device in devices:
        serial, name = _reading_keys(device)
        if serial and serial not in ('n/a', 'none'):
            by_serial.setdefault(serial, device['suremdm_device_id'])
        if name and name not in ('n/a', 'none'):
            by_name.setdefault(name, device['suremdm_device_id'])
    if not by_serial and not by_name:
        return {}
    readings = DeviceIdleReport.objects.filter(
        Q(serial_number__in=list(by_serial)) | Q(device_name__in=list(by_name)),
        reported_at__gte=start,
        reported_at__lte=end,
    ).order_by('reported_at')
    result = {}
    for reading in readings:
        device_id = by_serial.get(reading.serial_number) or by_name.get(reading.device_name)
        if device_id:
            result.setdefault(device_id, []).append(reading)
    return result


def idle_periods(readings, window_start, window_end, extend_to=None, offline_starts=()):
    """Stretches inside the window with no keyboard/mouse input on one device.

    Each reading proves no input from last_input_at to reported_at. With
    `extend_to`, the latest reading is taken to still hold until then (the
    device is online and its reading is fresh). A device that was already idle
    at its last reading before going offline (`offline_starts`) is taken to
    have stayed idle until it went offline, e.g. until it fell asleep.
    """
    periods = [(r.last_input_at, r.reported_at) for r in readings]
    for offline_start in offline_starts:
        before = [
            r for r in readings
            if r.reported_at <= offline_start and offline_start - r.reported_at <= IDLE_READING_FRESH
        ]
        if before:
            last = max(before, key=lambda r: r.reported_at)
            if last.idle_seconds >= 60:
                periods.append((last.last_input_at, offline_start))
    if extend_to and readings:
        latest = max(readings, key=lambda r: r.reported_at)
        periods.append((latest.last_input_at, max(extend_to, latest.reported_at)))
    clipped = [(max(start, window_start), min(end, window_end)) for start, end in periods]
    return union_periods(clipped)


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


def _idle_since(devices, readings_by_device, now):
    """When the employee's online devices were last used, if all of them are idle now.

    None when any online device has no fresh reading (no reporter, or it
    stopped reporting): it may be in use, so nobody is called idle.
    """
    latest_inputs = []
    for device in devices:
        if not device['online']:
            continue
        readings = [
            r for r in readings_by_device.get(device['suremdm_device_id'], [])
            if now - r.reported_at <= IDLE_READING_FRESH
        ]
        if not readings:
            return None
        latest_inputs.append(max(readings, key=lambda r: r.reported_at).last_input_at)
    return max(latest_inputs) if latest_inputs else None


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
        window = shift_window_at(employee.shift, now, employee_weekdays(employee))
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

        plans = [(employee, window, employee_devices(employee, index)) for employee, window in on_shift]
        readings_by_device = load_idle_readings(
            [device for _, _, devices in plans for device in devices], now - IDLE_READING_FRESH, now
        )

        for employee, (window_start, window_end), devices in plans:
            if not devices:
                continue
            tracked_ids.add(employee.id)
            online = any(device['online'] for device in devices)
            # SureMDM calls happen before taking the row lock.
            if online:
                reason = ShiftInactivityAlert.REASON_IDLE
                since = _idle_since(devices, readings_by_device, now)
                if since is not None:
                    since = max(since, window_start)
            else:
                reason = ShiftInactivityAlert.REASON_OFFLINE
                since = _offline_since(client, devices, window_start, now)
            with transaction.atomic():
                open_alert = (
                    ShiftInactivityAlert.objects.select_for_update()
                    .filter(employee=employee, resolved_at__isnull=True)
                    .first()
                )
                ended_by = (
                    ShiftInactivityAlert.RESOLVED_BACK_ONLINE
                    if open_alert and open_alert.reason == ShiftInactivityAlert.REASON_OFFLINE
                    else ShiftInactivityAlert.RESOLVED_ACTIVITY_RESUMED
                )
                if since is None:
                    # Online and in use (or no idle reporter): active.
                    if open_alert:
                        _resolve(open_alert, now, ended_by)
                        summary['resolved'] += 1
                    continue

                if open_alert and (
                    open_alert.reason != reason or abs(open_alert.inactive_since - since) > timedelta(minutes=1)
                ):
                    # Active again between checks, and inactive again since.
                    resolved_at = since if since > open_alert.inactive_since else now
                    _resolve(open_alert, resolved_at, ended_by)
                    summary['resolved'] += 1
                    open_alert = None
                if open_alert is None and now - since >= threshold:
                    ShiftInactivityAlert.objects.create(
                        employee=employee,
                        shift_name=employee.shift.name,
                        shift_start=window_start,
                        shift_end=window_end,
                        device_names=', '.join(filter(None, (d['name'] for d in devices)))[:500],
                        reason=reason,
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

    _prune_idle_readings(now)
    cache.set(LAST_RUN_CACHE_KEY, now, None)
    return summary


def _prune_idle_readings(now):
    from .models import DeviceIdleReport

    days = getattr(settings, 'DEVICE_IDLE_RETENTION_DAYS', 45)
    DeviceIdleReport.objects.filter(reported_at__lt=now - timedelta(days=days)).delete()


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
    try:
        from .shift_reports import record_pending_if_due

        # Saves finished shift days for the reports (at most hourly).
        record_pending_if_due()
    finally:
        _check_lock.release()
        close_old_connections()


# --- Report -----------------------------------------------------------------

def _minutes(delta):
    return round(delta.total_seconds() / 60, 1)


def shift_frame(window_start, window_end):
    """The 24 hours that belong to one shift day: the shift plus half the gap on each side.

    For a 10:30-19:30 shift that is 03:00 to 03:00 the next day. Frames of
    consecutive days meet exactly, so every minute belongs to one shift day.
    """
    gap_minutes = int((timedelta(hours=24) - (window_end - window_start)).total_seconds() // 60)
    start = window_start - timedelta(minutes=max(gap_minutes, 0) // 2)
    return start, start + timedelta(hours=24)


def clip_periods(periods, start, end):
    """The parts of `periods` inside [start, end)."""
    return [(max(a, start), min(b, end)) for a, b in periods if b > start and a < end]


def required_active_minutes():
    """Active time needed for a finished shift to count as completed (8 hours by default)."""
    return getattr(settings, 'SHIFT_REQUIRED_ACTIVE_HOURS', 8) * 60


def finished_shift_status(active_minutes):
    """'completed' with enough active time in the shift, else 'incomplete'."""
    return 'completed' if active_minutes >= required_active_minutes() else 'incomplete'


def outside_work_threshold():
    return timedelta(minutes=getattr(settings, 'SHIFT_OUTSIDE_WORK_MINUTES', 30))


# Outside-shift active stretches shorter than this are counted but not listed.
OUTSIDE_STRETCH_MIN = timedelta(minutes=15)


def _outside_summary(spans, offline, inactive, now, frame_ongoing):
    """Activity in the outside-shift spans [(part, start, end)] of a shift day."""
    summary = {
        'online_minutes': 0, 'active_minutes': 0, 'inactive_minutes': 0,
        'before_active_minutes': 0, 'after_active_minutes': 0, 'active_periods': [],
    }
    for part, start, end in spans:
        if end <= start:
            continue
        length = end - start
        span_offline = _total(clip_periods(offline, start, end))
        span_inactive = clip_periods(inactive, start, end)
        active = subtract_periods([(start, end)], span_inactive)
        active_total = _total(active)
        summary['online_minutes'] += _minutes(length - span_offline)
        summary['active_minutes'] += _minutes(active_total)
        summary['inactive_minutes'] += _minutes(length - active_total)
        if part == 'before':
            summary['before_active_minutes'] += _minutes(active_total)
        elif part == 'after':
            summary['after_active_minutes'] += _minutes(active_total)
        summary['active_periods'] += [
            {
                'start': a.astimezone(IST).isoformat(),
                'end': b.astimezone(IST).isoformat(),
                'minutes': _minutes(b - a),
                'part': part,
                'ongoing': frame_ongoing and b >= end and end >= now - timedelta(minutes=1),
            }
            for a, b in active
            if b - a >= OUTSIDE_STRETCH_MIN
        ]
    for key in ('online_minutes', 'active_minutes', 'inactive_minutes', 'before_active_minutes', 'after_active_minutes'):
        summary[key] = round(summary[key], 1)
    return summary


def shift_activity_report(day, client, now=None, employee_ids=None):
    """Per-employee activity for the shift day starting on IST date `day`.

    Covers the shift itself (offline, idle and active time, inactive stretches)
    and the rest of the day's 24-hour frame (see shift_frame) as "outside"
    activity: time the employee's devices were in use before or after the
    shift, or at all on a day that is not one of their shift days.
    `employee_ids` limits it to those employees (default: everyone with a shift).
    """
    from apps.employees.models import Employee

    now = now or timezone.now()
    threshold = inactivity_threshold()
    queryset = Employee.objects.filter(shift__isnull=False, status='active')
    if employee_ids is not None:
        queryset = queryset.filter(id__in=employee_ids)
    employees = list(
        queryset
        .select_related('shift')
        .prefetch_related('asset_allocations__asset')
        .order_by('full_name')
    )
    index = device_index(load_devices(client))

    plans = []
    for employee in employees:
        window_start, window_end = shift_window_for_date(employee.shift, day)
        frame_start, frame_end = shift_frame(window_start, window_end)
        devices = employee_devices(employee, index)
        working_day = day.weekday() in employee_weekdays(employee)
        plans.append((employee, window_start, window_end, frame_start, frame_end, devices, working_day))

    jobs = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for employee, _, _, frame_start, frame_end, devices, _ in plans:
            if frame_start >= now:
                continue
            for device in devices:
                jobs[(employee.id, device['suremdm_device_id'])] = pool.submit(
                    fetch_device_events, client, device['suremdm_device_id'], frame_start, min(frame_end, now)
                )
    events_by_key = {key: future.result() for key, future in jobs.items()}

    started = [plan for plan in plans if plan[3] < now and plan[5]]
    readings_by_device = {}
    if started:
        readings_by_device = load_idle_readings(
            [device for plan in started for device in plan[5]],
            min(plan[3] for plan in started),
            min(max(plan[4] for plan in started), now) + IDLE_READING_LOOKAHEAD,
        )

    rows = []
    for employee, window_start, window_end, frame_start, frame_end, devices, working_day in plans:
        effective_end = min(window_end, now)
        frame_effective_end = min(frame_end, now)
        frame_ongoing = now < frame_end
        row = {
            'employee': {
                'id': employee.id,
                'employee_id': employee.display_employee_id,
                'full_name': employee.full_name,
                'alias_name': employee.alias_name or '',
            },
            'shift': {
                'id': employee.shift.id,
                'name': employee.shift.name,
                'start_time_ist': employee.shift.start_time_ist.strftime('%H:%M'),
                'end_time_ist': employee.shift.end_time_ist.strftime('%H:%M'),
                'weekdays': list(employee_weekdays(employee)),
            },
            'window_start': window_start.isoformat(),
            'window_end': window_end.isoformat(),
            'frame_start': frame_start.isoformat(),
            'frame_end': frame_end.isoformat(),
            'devices': [
                {'name': d['name'], 'serial_number': d['serial_number'], 'online': d['online']}
                for d in devices
            ],
            'status': '',
            'inactive_since': None,
            'tracked_minutes': 0,
            'online_minutes': 0,
            'offline_minutes': 0,
            'idle_minutes': 0,
            'active_minutes': 0,
            'idle_tracking': False,
            'inactive_periods': [],
            'outside': None,
            'worked_outside': False,
        }
        rows.append(row)

        if not devices:
            row['status'] = 'no_device' if working_day else 'day_off'
            continue
        if frame_start >= now:
            row['status'] = 'upcoming' if working_day else 'day_off'
            continue

        in_shift_now = working_day and window_start <= now < window_end
        offline_lists, inactive_lists = [], []
        for device in devices:
            events = events_by_key.get((employee.id, device['suremdm_device_id']))
            if events is None:
                continue
            device_offline = offline_periods(events, frame_start, frame_effective_end)
            if frame_ongoing and device['online'] and device_offline and device_offline[-1][1] >= frame_effective_end:
                # Live status is online; the log just has not recorded the reconnect yet.
                device_offline = device_offline[:-1]
            readings = readings_by_device.get(device['suremdm_device_id'], [])
            if readings:
                row['idle_tracking'] = True
            fresh = readings and now - max(r.reported_at for r in readings) <= IDLE_READING_FRESH
            device_idle = idle_periods(
                readings,
                frame_start,
                frame_effective_end,
                extend_to=frame_effective_end if frame_ongoing and device['online'] and fresh else None,
                offline_starts=[start for start, _ in device_offline],
            )
            offline_lists.append(device_offline)
            # Idle time only counts while the device is up; offline time covers the rest.
            inactive_lists.append(union_periods(device_offline + subtract_periods(device_idle, device_offline)))
        if not offline_lists:
            row['status'] = 'log_unavailable'
            continue

        # The employee is offline / inactive only while all of their devices are.
        frame_offline = intersect_periods(offline_lists)
        frame_inactive = union_periods(intersect_periods(inactive_lists))

        # Outside the shift: before and after it, or the whole frame on a non-shift day.
        if working_day:
            spans = [
                ('before', frame_start, min(window_start, frame_effective_end)),
                ('after', window_end, frame_effective_end),
            ]
        else:
            spans = [('day_off', frame_start, frame_effective_end)]
        row['outside'] = _outside_summary(spans, frame_offline, frame_inactive, now, frame_ongoing)
        row['outside']['active_measured'] = row['idle_tracking']
        row['worked_outside'] = row['outside']['active_minutes'] >= outside_work_threshold().total_seconds() / 60

        if not working_day:
            # Not one of the employee's shift days: no expected shift, nothing counted against it.
            row['status'] = 'day_off'
            continue
        if window_start >= now:
            row['status'] = 'upcoming'
            continue

        offline = clip_periods(frame_offline, window_start, effective_end)
        inactive = clip_periods(frame_inactive, window_start, effective_end)
        idle = subtract_periods(inactive, offline)

        tracked = effective_end - window_start
        row['tracked_minutes'] = _minutes(tracked)
        row['offline_minutes'] = _minutes(_total(offline))
        row['online_minutes'] = _minutes(tracked - _total(offline))
        row['idle_minutes'] = _minutes(_total(idle))
        row['active_minutes'] = _minutes(tracked - _total(inactive))

        def reason(start, end):
            offline_part = _total(intersect_periods([[(start, end)], offline]))
            if offline_part >= end - start:
                return 'offline'
            return 'idle' if not offline_part else 'offline_and_idle'

        row['inactive_periods'] = [
            {
                'start': start.astimezone(IST).isoformat(),
                'end': end.astimezone(IST).isoformat(),
                'minutes': _minutes(end - start),
                'ongoing': in_shift_now and end >= effective_end,
                'reason': reason(start, end),
            }
            for start, end in inactive
            if end - start >= threshold
        ]

        if in_shift_now:
            ongoing = inactive and inactive[-1][1] >= effective_end
            offline_now = offline and offline[-1][1] >= effective_end
            stretch = effective_end - inactive[-1][0] if ongoing else timedelta()
            if ongoing:
                row['inactive_since'] = inactive[-1][0].astimezone(IST).isoformat()
            if offline_now:
                row['status'] = 'inactive' if stretch >= threshold else 'offline'
            elif ongoing and stretch >= threshold:
                row['status'] = 'idle'
            else:
                row['status'] = 'active'
                row['inactive_since'] = None
        else:
            # Shift over: completed only with enough active time (8 h by default).
            row['status'] = finished_shift_status(row['active_minutes'])

    return rows
