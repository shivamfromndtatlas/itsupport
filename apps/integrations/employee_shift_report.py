"""Per-employee shift activity reports: one detailed, day-by-day report per employee.

Built from the recorded shift days (ShiftActivityDay, see shift_reports.py)
and the inactivity alerts. Every date in the period gets a row, also days
without a record, so gaps are visible rather than silently missing. The PDF
and Excel files are made in employee_shift_report_export.py.
"""
from datetime import timedelta

from django.utils import timezone

from .shift_activity import IST, required_active_minutes
from .shift_reports import REASON_LABELS, _fmt, _fmt_ist, _ist_bounds, hours_minutes

STATUS_LABELS = {
    'completed': 'Shift Completed',
    'incomplete': 'Shift Incomplete',
    'day_off': 'Not a shift day',
    'no_device': 'No MDM device',
    'no_data': 'No data',
}
STRETCH_REASONS = {'offline': 'offline', 'idle': 'idle', 'offline_and_idle': 'idle, then offline'}
PART_LABELS = {'before': 'before shift', 'after': 'after shift', 'day_off': 'non-shift day'}
WEEKDAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
MAX_EMPLOYEES = 300


def _time_of(iso):
    """'2:05 PM' from an ISO timestamp (already IST)."""
    if not iso or len(iso) < 16:
        return ''
    hour, minute = int(iso[11:13]), iso[14:16]
    return f"{hour % 12 or 12}:{minute} {'AM' if hour < 12 else 'PM'}"


def short_duration(minutes):
    """48 -> '48m', 126 -> '2h 6m', 120 -> '2h'."""
    total = int(round(minutes or 0))
    hours, mins = divmod(total, 60)
    if not hours:
        return f'{mins}m'
    return f'{hours}h {mins}m' if mins else f'{hours}h'


def _hours(minutes):
    return round((minutes or 0) / 60, 2)


def _shift_text(employee):
    shift = employee.shift
    if shift is None:
        return 'No shift assigned'
    from apps.employees.models import WEEKDAY_NAMES as SHORT_DAYS

    from .shift_activity import employee_weekdays

    days = sorted(employee_weekdays(employee))
    if days == list(range(days[0], days[-1] + 1)) and len(days) > 2:
        day_text = f'{SHORT_DAYS[days[0]]}–{SHORT_DAYS[days[-1]]}'
    else:
        day_text = ', '.join(SHORT_DAYS[d] for d in days) or 'no days'
    return f'{shift.name}: {shift.start_time_ist:%H:%M}–{shift.end_time_ist:%H:%M} IST, {day_text}'


def duration_text(start, end):
    return _fmt(start) if start == end else f'{_fmt(start)} – {_fmt(end)}'


def _day_row(day, record, alerts):
    row = {
        'date': day.isoformat(),
        'date_text': f'{day.day} {day:%b %Y}',
        'weekday': day.strftime('%a'),
        'weekday_index': day.weekday(),
        'status': 'no_data',
        'status_label': STATUS_LABELS['no_data'],
        'shift': '',
        'shift_minutes': 0,
        'active_minutes': 0,
        'inactive_minutes': 0,
        'offline_minutes': 0,
        'idle_minutes': 0,
        'idle_tracking': False,
        'active_pct': None,
        'stretches': [],
        'stretch_count': 0,
        'longest_stretch_minutes': 0,
        'outside_active_minutes': 0,
        'outside_before_minutes': 0,
        'outside_after_minutes': 0,
        'outside_periods': [],
        'worked_outside': False,
        'alerts': len(alerts),
        'devices': '',
    }
    if record is None:
        return row
    details = record.details if isinstance(record.details, dict) else {}
    tracked = record.tracked_minutes
    row.update({
        'status': record.status,
        'status_label': STATUS_LABELS.get(record.status, record.status),
        'shift': f'{record.shift_name} ({record.shift_start_ist:%H:%M}–{record.shift_end_ist:%H:%M})',
        'shift_minutes': tracked,
        'active_minutes': record.active_minutes,
        'inactive_minutes': max(tracked - record.active_minutes, 0),
        'offline_minutes': record.offline_minutes,
        'idle_minutes': record.idle_minutes,
        'idle_tracking': record.idle_tracking,
        'active_pct': round(record.active_minutes / tracked * 100) if tracked else None,
        'stretch_count': record.inactive_periods,
        'longest_stretch_minutes': record.longest_inactive_minutes,
        'stretches': [
            {
                'from': _time_of(p.get('start')),
                'to': _time_of(p.get('end')),
                'minutes': p.get('minutes') or 0,
                'reason': STRETCH_REASONS.get(p.get('reason'), 'device offline'),
            }
            for p in details.get('inactive_periods', [])
        ],
        'outside_active_minutes': record.outside_active_minutes,
        'outside_before_minutes': record.outside_before_active_minutes,
        'outside_after_minutes': record.outside_after_active_minutes,
        'outside_periods': [
            {
                'from': _time_of(p.get('start')),
                'to': _time_of(p.get('end')),
                'minutes': p.get('minutes') or 0,
                'part': PART_LABELS.get(p.get('part'), p.get('part') or ''),
            }
            for p in details.get('outside_periods', [])
        ],
        'worked_outside': record.worked_outside,
        'devices': record.device_names,
    })
    return row


def _stretch_text(row):
    """One line per break, '10:42 AM – 11:30 AM (48m, offline)', or a count when times were not kept."""
    if row['stretches']:
        return '\n'.join(
            f"{s['from']} – {s['to']} ({short_duration(s['minutes'])}, {s['reason']})" for s in row['stretches']
        )
    if row['stretch_count']:
        return f"{row['stretch_count']} break(s), longest {short_duration(row['longest_stretch_minutes'])}"
    return ''


def _outside_text(row):
    if not row['outside_active_minutes']:
        return ''
    word = 'Active' if row['idle_tracking'] else 'Online'
    if row['status'] == 'day_off':
        text = f"{word} {hours_minutes(row['outside_active_minutes'])} on a non-shift day"
    else:
        text = (
            f"{word} {hours_minutes(row['outside_active_minutes'])} "
            f"(before {hours_minutes(row['outside_before_minutes'])}, after {hours_minutes(row['outside_after_minutes'])})"
        )
    if row['outside_periods']:
        text += '\n' + '\n'.join(f"{p['from']} – {p['to']} ({short_duration(p['minutes'])}, {p['part']})" for p in row['outside_periods'])
    return text


def _summary_lines(name, totals, required_hours, start, end):
    """Plain-language sentences for a non-technical reader."""
    lines = []
    if not totals['tracked_days'] and not totals['days_off_worked']:
        if totals['no_device_days']:
            return [f'{name} had no MDM-managed device on their shift days, so no activity could be measured.']
        return [f'No shift activity was recorded for {name} in this period.']
    lines.append(
        f"{name} had {totals['shift_days']} scheduled shift day(s) in this period and activity was measured on "
        f"{totals['tracked_days']} of them."
    )
    lines.append(
        f"Across those shifts {name} was active for {hours_minutes(totals['active_minutes'])} out of "
        f"{hours_minutes(totals['shift_minutes'])} of shift time ({totals['active_pct']}%), and inactive for "
        f"{hours_minutes(totals['inactive_minutes'])}."
    )
    lines.append(
        f"{totals['completed']} shift(s) were completed with at least {required_hours:g} active hours; "
        f"{totals['incomplete']} fell short. On average {name} was active for "
        f"{hours_minutes(totals['avg_active_minutes'])} per shift."
    )
    if totals['best_day']:
        lines.append(
            f"Most active shift: {totals['best_day']['date_text']} ({hours_minutes(totals['best_day']['active_minutes'])}). "
            f"Least active shift: {totals['worst_day']['date_text']} ({hours_minutes(totals['worst_day']['active_minutes'])})."
        )
    if totals['stretch_count']:
        lines.append(
            f"There were {totals['stretch_count']} inactive break(s) of {totals['threshold_minutes']} minutes or more "
            f"during shifts; the longest lasted {hours_minutes(totals['longest_stretch_minutes'])}."
        )
    if totals['outside_active_minutes']:
        word = 'active' if totals['idle_tracking'] else 'online'
        lines.append(
            f"Outside shift hours {name}'s device was {word} for {hours_minutes(totals['outside_active_minutes'])} in total, "
            f"with {totals['days_worked_outside']} day(s) of 30+ minutes"
            + (f", including {totals['days_off_worked']} non-shift day(s)." if totals['days_off_worked'] else '.')
        )
    if totals['alerts']:
        lines.append(f"{totals['alerts']} inactivity alert(s) were raised during shifts.")
    if totals['no_data_days']:
        lines.append(f"{totals['no_data_days']} day(s) in the period have no recorded data.")
    return lines


def _totals(rows, threshold_minutes):
    tracked = [r for r in rows if r['status'] in ('completed', 'incomplete')]
    totals = {
        'shift_days': len([r for r in rows if r['status'] in ('completed', 'incomplete', 'no_device')]),
        'tracked_days': len(tracked),
        'completed': len([r for r in rows if r['status'] == 'completed']),
        'incomplete': len([r for r in rows if r['status'] == 'incomplete']),
        'no_device_days': len([r for r in rows if r['status'] == 'no_device']),
        'days_off': len([r for r in rows if r['status'] == 'day_off']),
        'no_data_days': len([r for r in rows if r['status'] == 'no_data']),
        'shift_minutes': sum(r['shift_minutes'] for r in tracked),
        'active_minutes': sum(r['active_minutes'] for r in tracked),
        'inactive_minutes': sum(r['inactive_minutes'] for r in tracked),
        'offline_minutes': sum(r['offline_minutes'] for r in tracked),
        'idle_minutes': sum(r['idle_minutes'] for r in tracked),
        'idle_tracking': any(r['idle_tracking'] for r in rows),
        'stretch_count': sum(r['stretch_count'] for r in tracked),
        'longest_stretch_minutes': max((r['longest_stretch_minutes'] for r in tracked), default=0),
        'outside_active_minutes': sum(r['outside_active_minutes'] for r in rows),
        'outside_before_minutes': sum(r['outside_before_minutes'] for r in rows),
        'outside_after_minutes': sum(r['outside_after_minutes'] for r in rows),
        'days_worked_outside': len([r for r in rows if r['worked_outside']]),
        'days_off_worked': len([r for r in rows if r['worked_outside'] and r['status'] == 'day_off']),
        'alerts': sum(r['alerts'] for r in rows),
        'threshold_minutes': threshold_minutes,
    }
    totals['active_pct'] = round(totals['active_minutes'] / totals['shift_minutes'] * 100) if totals['shift_minutes'] else 0
    totals['avg_active_minutes'] = totals['active_minutes'] / len(tracked) if tracked else 0
    best = max(tracked, key=lambda r: r['active_minutes'], default=None)
    worst = min(tracked, key=lambda r: r['active_minutes'], default=None)
    totals['best_day'] = best
    totals['worst_day'] = worst
    # Average active hours per weekday, for the "pattern" chart.
    by_weekday = []
    for index, name in enumerate(WEEKDAY_NAMES):
        days = [r for r in tracked if r['weekday_index'] == index]
        if days:
            by_weekday.append({
                'weekday': name,
                'days': len(days),
                'avg_active_minutes': sum(r['active_minutes'] for r in days) / len(days),
                'avg_inactive_minutes': sum(r['inactive_minutes'] for r in days) / len(days),
            })
    totals['by_weekday'] = by_weekday
    return totals


def build_employee_reports(start, end, period_label='', employee_ids=None, core_processes=None,
                           shift_names=None, today=None):
    """One report dict per employee, for the IST shift dates start..end."""
    from apps.employees.models import Employee

    from .models import ShiftActivityDay, ShiftInactivityAlert
    from .shift_activity import inactivity_threshold

    today = today or timezone.now().astimezone(IST).date()
    last_day = min(end, today)

    days = ShiftActivityDay.objects.filter(date__gte=start, date__lte=end)
    if core_processes:
        days = days.filter(core_process_code__in=core_processes)
    if shift_names:
        days = days.filter(shift_name__in=shift_names)
    if employee_ids:
        days = days.filter(employee_id__in=employee_ids)
    records = {}
    for record in days:
        records.setdefault(record.employee_id, {})[record.date] = record

    wanted = set(employee_ids or []) | set(records)
    employees = list(
        Employee.objects.filter(id__in=wanted).select_related('shift').order_by('full_name')[:MAX_EMPLOYEES]
    )

    window_start, window_end = _ist_bounds(start, end)
    alerts_by_employee = {}
    for alert in ShiftInactivityAlert.objects.filter(
        employee_id__in=[e.id for e in employees], shift_start__gte=window_start, shift_start__lt=window_end,
    ).order_by('inactive_since'):
        alerts_by_employee.setdefault(alert.employee_id, []).append(alert)

    threshold_minutes = int(inactivity_threshold().total_seconds() // 60)
    required_hours = required_active_minutes() / 60
    generated_at = timezone.now().astimezone(IST)
    reports = []
    for employee in employees:
        employee_records = records.get(employee.id, {})
        alerts = alerts_by_employee.get(employee.id, [])
        alerts_by_day = {}
        for alert in alerts:
            alerts_by_day.setdefault(alert.shift_start.astimezone(IST).date(), []).append(alert)

        rows = []
        day = start
        while day <= last_day:
            rows.append(_day_row(day, employee_records.get(day), alerts_by_day.get(day, [])))
            day += timedelta(days=1)
        for row in rows:
            row['stretch_text'] = _stretch_text(row)
            row['outside_text'] = _outside_text(row)

        latest = max(employee_records.values(), key=lambda r: r.date, default=None)
        other_shifts = sorted({r.shift_name for r in employee_records.values()} - {getattr(employee.shift, 'name', '')})
        shift_text = _shift_text(employee)
        if other_shifts:
            shift_text += f" (also worked: {', '.join(other_shifts)} in this period)"
        totals = _totals(rows, threshold_minutes)
        reports.append({
            'employee': {
                'id': employee.id,
                'full_name': employee.full_name,
                'alias_name': employee.alias_name or '—',
                'employee_id': employee.display_employee_id,
                'core_process': employee.core_process_name or (latest.core_process_name if latest else '') or '—',
                'shift': shift_text,
            },
            'period': {
                'start': start.isoformat(),
                'end': end.isoformat(),
                'label': period_label or duration_text(start, end),
                'duration': duration_text(start, end),
                'single_day': start == end,
                'shown_until': last_day.isoformat(),
            },
            'generated_at': generated_at.strftime('%d %b %Y, %H:%M IST'),
            'required_active_hours': required_hours,
            'threshold_minutes': threshold_minutes,
            'days': rows,
            'totals': totals,
            'summary': _summary_lines(employee.full_name, totals, required_hours, start, end),
            'alerts': [
                {
                    'date': alert.shift_start.astimezone(IST).strftime('%d %b %Y'),
                    'reason': REASON_LABELS.get(alert.reason, alert.reason),
                    'from': _time_of(alert.inactive_since.astimezone(IST).isoformat()),
                    'to': _time_of(alert.resolved_at.astimezone(IST).isoformat()) if alert.resolved_at else 'still open',
                    'minutes': round(((alert.resolved_at or timezone.now()) - alert.inactive_since).total_seconds() / 60),
                    'ended_by': alert.get_resolution_display() if alert.resolution else 'Open',
                }
                for alert in alerts
            ],
        })
    return reports


def chart_buckets(rows):
    """Day-wise rows grouped for charts: days up to 62 days, then weeks, then months.

    Returns (unit, [{label, active_hours, inactive_hours, outside_hours}]).
    """
    if len(rows) <= 62:
        unit = 'day'
        key = lambda r: r['date']  # noqa: E731
        label = lambda r: f"{r['date'][8:10]} {r['weekday'][:2]}"  # noqa: E731
    elif len(rows) <= 190:
        unit = 'week'
        key = lambda r: r['date'][:4] + '-W' + str(_week_start(r['date']))  # noqa: E731
        label = lambda r: 'wk ' + _week_start(r['date']).strftime('%d %b')  # noqa: E731
    else:
        unit = 'month'
        key = lambda r: r['date'][:7]  # noqa: E731
        label = lambda r: _month_label(r['date'])  # noqa: E731
    buckets, order = {}, []
    for row in rows:
        k = key(row)
        if k not in buckets:
            buckets[k] = {'label': label(row), 'active_hours': 0, 'inactive_hours': 0, 'outside_hours': 0}
            order.append(k)
        if row['status'] in ('completed', 'incomplete'):
            buckets[k]['active_hours'] += row['active_minutes'] / 60
            buckets[k]['inactive_hours'] += row['inactive_minutes'] / 60
        buckets[k]['outside_hours'] += row['outside_active_minutes'] / 60
    return unit, [buckets[k] for k in order]


def _week_start(iso):
    from datetime import date

    day = date.fromisoformat(iso)
    return day - timedelta(days=day.weekday())


def _month_label(iso):
    from datetime import date

    return date.fromisoformat(iso).strftime('%b %Y')


__all__ = ['build_employee_reports', 'chart_buckets', 'duration_text', 'STATUS_LABELS', '_hours']
