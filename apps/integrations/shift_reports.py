"""Shift activity reports: daily records, periods and grouped totals.

Live shift activity (shift_activity.shift_activity_report) needs one SureMDM
device-log call per device per day, which is far too slow for a month or a
year. So each employee's finished shift day is recorded once as a
ShiftActivityDay row, and reports add those rows up:

* record_pending_days() records every finished shift day of the last week that
  is not recorded yet. It runs in the background at most once an hour (after
  the inactivity check) and from the check_shift_inactivity command.
* record_shift_activity --from/--to backfills older days, as far back as
  SureMDM still has device logs.
* build_report() groups the recorded days by employee, core process or shift
  over a day, week, month, quarter, year or custom range.

Dates are IST shift days: an overnight shift counts on the day it starts.
"""
import logging
import threading
from datetime import date, datetime, time, timedelta

from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone

from .shift_activity import (
    IST,
    inactivity_threshold,
    outside_work_threshold,
    required_active_minutes,
    shift_activity_report,
    shift_frame,
    shift_window_for_date,
)

logger = logging.getLogger(__name__)

# Statuses that will not change any more once the shift is over. A failed
# SureMDM log read (log_unavailable) is retried instead of recorded.
FINAL_STATUSES = {'completed', 'incomplete', 'day_off', 'no_device'}
RECORD_LOOKBACK_DAYS = 7
RECORD_INTERVAL = timedelta(hours=1)
RECORD_CACHE_KEY = 'shift_activity:last_record'
MAX_RANGE_DAYS = 732
_record_lock = threading.Lock()

PERIOD_TYPES = ['day', 'week', 'month', 'quarter', 'year', 'custom']
GROUP_BY_LABELS = {'employee': 'Employee', 'core_process': 'Core process', 'shift': 'Shift'}
STATUS_LABELS = {
    'completed': 'Shift completed',
    'incomplete': 'Shift incomplete',
    'day_off': 'Not a shift day',
    'no_device': 'No MDM device',
}
REASON_LABELS = {'offline': 'Device offline', 'idle': 'No keyboard/mouse input'}


# --- Recording ----------------------------------------------------------------

def _parse_iso(value):
    return datetime.fromisoformat(value) if value else None


def record_day(day, client, now=None, employee_ids=None):
    """Record the finished shift days starting on `day`. Returns how many were saved."""
    from apps.employees.models import Employee

    from .models import ShiftActivityDay

    now = now or timezone.now()
    threshold_minutes = inactivity_threshold().total_seconds() / 60
    rows = shift_activity_report(day, client, now=now, employee_ids=employee_ids)
    employees = Employee.objects.in_bulk([row['employee']['id'] for row in rows])
    saved = 0
    for row in rows:
        # Wait for the whole 24-hour frame, so after-shift activity is complete.
        if row['status'] not in FINAL_STATUSES or _parse_iso(row['frame_end']) > now:
            continue
        employee = employees.get(row['employee']['id'])
        if employee is None:
            continue
        periods = row['inactive_periods']
        outside = row.get('outside') or {}
        ShiftActivityDay.objects.update_or_create(
            employee=employee,
            date=day,
            defaults={
                'employee_code': row['employee']['employee_id'] or '',
                'employee_name': row['employee']['full_name'],
                'core_process_code': employee.core_process_code or '',
                'core_process_name': employee.core_process_name or '',
                'shift_name': row['shift']['name'],
                'shift_start_ist': time.fromisoformat(row['shift']['start_time_ist']),
                'shift_end_ist': time.fromisoformat(row['shift']['end_time_ist']),
                'status': row['status'],
                'device_names': ', '.join(filter(None, (d['name'] for d in row['devices'])))[:500],
                'tracked_minutes': row['tracked_minutes'],
                'online_minutes': row['online_minutes'],
                'offline_minutes': row['offline_minutes'],
                'idle_minutes': row.get('idle_minutes', 0),
                'active_minutes': row.get('active_minutes', row['online_minutes']),
                'idle_tracking': row.get('idle_tracking', False),
                'inactive_periods': len([p for p in periods if p['minutes'] >= threshold_minutes]),
                'inactive_minutes': round(sum(p['minutes'] for p in periods), 1),
                'longest_inactive_minutes': max((p['minutes'] for p in periods), default=0),
                'outside_online_minutes': outside.get('online_minutes', 0),
                'outside_active_minutes': outside.get('active_minutes', 0),
                'outside_inactive_minutes': outside.get('inactive_minutes', 0),
                'outside_before_active_minutes': outside.get('before_active_minutes', 0),
                'outside_after_active_minutes': outside.get('after_active_minutes', 0),
                'worked_outside': row.get('worked_outside', False),
                'details': {
                    'inactive_periods': [
                        {key: p.get(key) for key in ('start', 'end', 'minutes', 'reason')} for p in periods
                    ],
                    'outside_periods': [
                        {key: p.get(key) for key in ('start', 'end', 'minutes', 'part')}
                        for p in outside.get('active_periods', [])
                    ],
                },
            },
        )
        saved += 1
    return saved


def record_pending_days(client, now=None, lookback_days=RECORD_LOOKBACK_DAYS):
    """Record every finished, not yet recorded shift day of the last `lookback_days` days."""
    from apps.employees.models import Employee

    from .models import ShiftActivityDay

    now = now or timezone.now()
    today = now.astimezone(IST).date()
    employees = list(Employee.objects.filter(shift__isnull=False, status='active').select_related('shift'))
    saved = 0
    for offset in range(lookback_days, -1, -1):
        day = today - timedelta(days=offset)
        done = set(ShiftActivityDay.objects.filter(date=day).values_list('employee_id', flat=True))
        due = [
            employee.id for employee in employees
            if employee.id not in done and shift_frame(*shift_window_for_date(employee.shift, day))[1] <= now
        ]
        if due:
            saved += record_day(day, client, now=now, employee_ids=due)
    return saved


def record_pending_if_due():
    """Run record_pending_days() when it has not run in the last hour. Never raises."""
    from .shift_activity import get_configured_client

    last = cache.get(RECORD_CACHE_KEY)
    if last and timezone.now() - last < RECORD_INTERVAL:
        return None
    if not _record_lock.acquire(blocking=False):
        return None
    try:
        client = get_configured_client()
        if client is None:
            return None
        cache.set(RECORD_CACHE_KEY, timezone.now(), None)
        return record_pending_days(client)
    except Exception:  # noqa: BLE001 - recording must never break the caller
        logger.exception('Recording shift activity days failed')
        return None
    finally:
        _record_lock.release()
        close_old_connections()


# --- Periods ------------------------------------------------------------------

def _fmt(day):
    return f'{day.day} {day:%b %Y}'


def resolve_period(period_type, ref=None, start=None, end=None):
    """(start, end, label) for a period type and a reference date (or a custom range)."""
    ref = ref or timezone.localdate()
    if period_type == 'day':
        return ref, ref, _fmt(ref)
    if period_type == 'week':
        first = ref - timedelta(days=ref.weekday())
        last = first + timedelta(days=6)
        return first, last, f'Week {_fmt(first)} – {_fmt(last)}'
    if period_type == 'month':
        first = ref.replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        return first, last, f'{first:%B %Y}'
    if period_type == 'quarter':
        quarter = (ref.month - 1) // 3
        first = date(ref.year, quarter * 3 + 1, 1)
        last = (date(ref.year, quarter * 3 + 3, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        return first, last, f'Q{quarter + 1} {ref.year} ({first:%b} – {last:%b})'
    if period_type == 'year':
        return date(ref.year, 1, 1), date(ref.year, 12, 31), str(ref.year)
    if period_type == 'custom':
        if not start or not end:
            raise ValueError('Choose a start and an end date.')
        if end < start:
            raise ValueError('The end date is before the start date.')
        if (end - start).days >= MAX_RANGE_DAYS:
            raise ValueError('Choose a range of at most two years.')
        return start, end, f'{_fmt(start)} – {_fmt(end)}'
    raise ValueError(f'Unknown period "{period_type}".')


# --- Grouped totals -------------------------------------------------------------

def _hours(minutes):
    return round(minutes / 60, 1)


def hours_minutes(minutes):
    """'2 h 05 m' from minutes."""
    total = int(round(minutes or 0))
    return f'{total // 60} h {total % 60:02d} m'


def outside_note(day):
    """'Active 1 h 20 m, inactive 13 h 40 m outside shift (before 0 h 30 m, after 0 h 50 m)'."""
    if day.status == 'no_device':
        return ''
    word = 'active' if day.idle_tracking else 'online'
    where = 'on a non-shift day' if day.status == 'day_off' else 'outside shift'
    text = (
        f'{word.capitalize()} {hours_minutes(day.outside_active_minutes)}, '
        f'inactive {hours_minutes(day.outside_inactive_minutes)} {where}'
    )
    if day.status != 'day_off' and day.outside_active_minutes:
        text += (
            f' (before shift {hours_minutes(day.outside_before_active_minutes)}, '
            f'after shift {hours_minutes(day.outside_after_active_minutes)})'
        )
    return text


class _Totals:
    def __init__(self):
        self.employees = set()
        self.shift_days = 0
        self.tracked_days = 0
        self.completed_days = 0
        self.incomplete_days = 0
        self.no_device_days = 0
        self.days_off = 0
        self.tracked = self.online = self.offline = self.idle = self.active = 0.0
        self.inactive_periods = 0
        self.inactive_minutes = 0.0
        self.longest = 0.0
        self.days_with_inactivity = 0
        self.idle_tracked_days = 0
        self.alerts_offline = 0
        self.alerts_idle = 0
        self.outside_active = self.outside_online = self.outside_inactive = 0.0
        self.outside_before = self.outside_after = 0.0
        self.days_worked_outside = 0
        self.days_off_worked = 0

    def add_day(self, day):
        self.employees.add(day.employee_id)
        self.outside_active += day.outside_active_minutes
        self.outside_online += day.outside_online_minutes
        self.outside_inactive += day.outside_inactive_minutes
        self.outside_before += day.outside_before_active_minutes
        self.outside_after += day.outside_after_active_minutes
        if day.worked_outside:
            self.days_worked_outside += 1
            if day.status == 'day_off':
                self.days_off_worked += 1
        if day.status == 'day_off':
            self.days_off += 1
            return
        self.shift_days += 1
        if day.status == 'no_device':
            self.no_device_days += 1
            return
        self.tracked_days += 1
        if day.status == 'completed':
            self.completed_days += 1
        else:
            self.incomplete_days += 1
        self.tracked += day.tracked_minutes
        self.online += day.online_minutes
        self.offline += day.offline_minutes
        self.idle += day.idle_minutes
        self.active += day.active_minutes
        self.inactive_periods += day.inactive_periods
        self.inactive_minutes += day.inactive_minutes
        self.longest = max(self.longest, day.longest_inactive_minutes)
        self.days_with_inactivity += 1 if day.inactive_periods else 0
        self.idle_tracked_days += 1 if day.idle_tracking else 0

    def add_alert(self, alert):
        if alert.reason == 'idle':
            self.alerts_idle += 1
        else:
            self.alerts_offline += 1

    def as_dict(self):
        return {
            'employees': len(self.employees),
            'shift_days': self.shift_days,
            'tracked_days': self.tracked_days,
            'completed_days': self.completed_days,
            'incomplete_days': self.incomplete_days,
            'no_device_days': self.no_device_days,
            'days_off': self.days_off,
            'tracked_hours': _hours(self.tracked),
            'online_hours': _hours(self.online),
            'offline_hours': _hours(self.offline),
            'idle_hours': _hours(self.idle),
            'active_hours': _hours(self.active),
            'active_pct': round(self.active / self.tracked * 100, 1) if self.tracked else None,
            'avg_active_hours': _hours(self.active / self.tracked_days) if self.tracked_days else None,
            'inactive_periods': self.inactive_periods,
            'inactive_hours': _hours(self.inactive_minutes),
            'longest_inactive_minutes': round(self.longest, 1),
            'days_with_inactivity': self.days_with_inactivity,
            'idle_tracked_days': self.idle_tracked_days,
            'alerts_offline': self.alerts_offline,
            'alerts_idle': self.alerts_idle,
            'outside_active_hours': _hours(self.outside_active),
            'outside_active_text': hours_minutes(self.outside_active),
            'outside_online_hours': _hours(self.outside_online),
            'outside_inactive_hours': _hours(self.outside_inactive),
            'outside_before_hours': _hours(self.outside_before),
            'outside_after_hours': _hours(self.outside_after),
            'days_worked_outside': self.days_worked_outside,
            'days_off_worked': self.days_off_worked,
        }


def _group_key(day, group_by):
    if group_by == 'employee':
        return day.employee_id, day.employee_name
    if group_by == 'core_process':
        return day.core_process_code, day.core_process_name or day.core_process_code or 'No core process'
    return day.shift_name, day.shift_name


def _ist_bounds(start, end):
    return (
        datetime.combine(start, time.min, tzinfo=IST),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=IST),
    )


def _fmt_ist(moment):
    return moment.astimezone(IST).strftime('%Y-%m-%d %H:%M') if moment else ''


def build_report(group_by, start, end, period_type='custom', period_label='',
                 employee_ids=None, core_processes=None, shift_names=None):
    """Grouped shift activity totals for the recorded days in [start, end]."""
    from .models import ShiftActivityDay, ShiftInactivityAlert

    if group_by not in GROUP_BY_LABELS:
        raise ValueError(f'Unknown grouping "{group_by}".')

    days = ShiftActivityDay.objects.filter(date__gte=start, date__lte=end)
    if employee_ids:
        days = days.filter(employee_id__in=employee_ids)
    if core_processes:
        days = days.filter(core_process_code__in=core_processes)
    if shift_names:
        days = days.filter(shift_name__in=shift_names)
    days = list(days.order_by('date', 'employee_name'))

    # Alerts are counted against the recorded shift day they happened in.
    day_lookup = {(d.employee_id, d.date): d for d in days}
    window_start, window_end = _ist_bounds(start, end)
    alerts = []
    for alert in (
        ShiftInactivityAlert.objects.filter(
            shift_start__gte=window_start, shift_start__lt=window_end,
            employee_id__in={d.employee_id for d in days},
        ).order_by('inactive_since')
    ):
        day = day_lookup.get((alert.employee_id, alert.shift_start.astimezone(IST).date()))
        if day is not None:
            alerts.append((alert, day))

    groups, totals = {}, _Totals()
    latest = {}
    for day in days:
        key, label = _group_key(day, group_by)
        groups.setdefault(key, (label, _Totals()))[1].add_day(day)
        totals.add_day(day)
        latest[key] = day
    for alert, day in alerts:
        groups[_group_key(day, group_by)[0]][1].add_alert(alert)
        totals.add_alert(alert)

    group_rows = []
    for key, (label, group_totals) in groups.items():
        row = {'key': key, 'label': label, **group_totals.as_dict()}
        if group_by == 'employee':
            last = latest[key]
            row.update({
                'employee_code': last.employee_code,
                'core_process': last.core_process_name or last.core_process_code,
                'shift': last.shift_name,
            })
        group_rows.append(row)
    group_rows.sort(key=lambda row: str(row['label']).lower())

    first_recorded = ShiftActivityDay.objects.order_by('date').values_list('date', flat=True).first()
    return {
        'period': {
            'type': period_type,
            'start': start.isoformat(),
            'end': end.isoformat(),
            'label': period_label or f'{_fmt(start)} – {_fmt(end)}',
        },
        'group_by': group_by,
        'group_label': GROUP_BY_LABELS[group_by],
        'generated_at': timezone.now().astimezone(IST).isoformat(),
        'threshold_minutes': int(inactivity_threshold().total_seconds() // 60),
        'outside_work_minutes': int(outside_work_threshold().total_seconds() // 60),
        'required_active_hours': required_active_minutes() / 60,
        'first_recorded_date': first_recorded.isoformat() if first_recorded else None,
        'groups': group_rows,
        'totals': totals.as_dict(),
        'days': [
            {
                'date': d.date.isoformat(),
                'weekday': d.date.strftime('%a'),
                'employee_id': d.employee_id,
                'employee_code': d.employee_code,
                'employee_name': d.employee_name,
                'core_process': d.core_process_name or d.core_process_code,
                'shift': d.shift_name,
                'shift_time': f'{d.shift_start_ist:%H:%M}–{d.shift_end_ist:%H:%M} IST',
                'status': d.status,
                'status_label': STATUS_LABELS.get(d.status, d.status),
                'devices': d.device_names,
                'tracked_hours': _hours(d.tracked_minutes),
                'online_hours': _hours(d.online_minutes),
                'offline_hours': _hours(d.offline_minutes),
                'idle_hours': _hours(d.idle_minutes) if d.idle_tracking else None,
                'active_hours': _hours(d.active_minutes),
                'inactive_periods': d.inactive_periods,
                'longest_inactive_minutes': d.longest_inactive_minutes,
                'outside_active_hours': _hours(d.outside_active_minutes),
                'outside_inactive_hours': _hours(d.outside_inactive_minutes),
                'outside_before_hours': _hours(d.outside_before_active_minutes),
                'outside_after_hours': _hours(d.outside_after_active_minutes),
                'worked_outside': 'Yes' if d.worked_outside else '',
                'outside_note': outside_note(d),
            }
            for d in days
        ],
        'alerts': [
            {
                'date': day.date.isoformat(),
                'employee_code': day.employee_code,
                'employee_name': day.employee_name,
                'core_process': day.core_process_name or day.core_process_code,
                'shift': alert.shift_name,
                'reason': REASON_LABELS.get(alert.reason, alert.reason),
                'inactive_since': _fmt_ist(alert.inactive_since),
                'resolved_at': _fmt_ist(alert.resolved_at),
                'minutes': round(((alert.resolved_at or timezone.now()) - alert.inactive_since).total_seconds() / 60, 1),
                'resolution': alert.get_resolution_display() if alert.resolution else 'Open',
                'devices': alert.device_names,
            }
            for alert, day in alerts
        ],
    }
