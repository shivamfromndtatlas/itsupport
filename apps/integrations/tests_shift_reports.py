from datetime import date, time, timedelta
from io import BytesIO
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from apps.allocation.models import AssetAllocation
from apps.employees.models import Employee
from apps.integrations import shift_activity, shift_reports
from apps.integrations.models import DeviceIdleReport, ShiftActivityDay, ShiftInactivityAlert
from apps.integrations.shift_reports import build_report, record_day, record_pending_days, resolve_period
from apps.integrations.tests_shift_activity import FakeClient, ist, log_row, raw_device
from apps.inventory.models import Asset, AssetType
from apps.organisations.models import Shift
from apps.users.models import User


def make_employee(code, name, shift, core='06TMP', serial=None):
    employee = Employee.objects.create(
        employee_id=code, full_name=name, official_email=f'{code.lower()}@example.com',
        shift=shift, core_process_code=core, core_process_name=dict(Employee.CORE_PROCESS_CHOICES).get(core, ''),
    )
    if serial:
        laptop, _ = AssetType.objects.get_or_create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id=f'LAP-{code}', serial_number=serial, asset_type=laptop, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=employee, assigned_date='2026-12-01', status='active')
    return employee


def make_day(employee, day, status='completed', tracked=540, offline=60, idle=0, periods=1, longest=60):
    return ShiftActivityDay.objects.create(
        employee=employee, date=day, employee_code=employee.employee_id, employee_name=employee.full_name,
        core_process_code=employee.core_process_code, core_process_name=employee.core_process_name,
        shift_name=employee.shift.name if employee.shift else 'Day Shift',
        shift_start_ist=time(10, 30), shift_end_ist=time(19, 30), status=status,
        tracked_minutes=tracked if status in ('completed', 'incomplete') else 0,
        online_minutes=tracked - offline if status in ('completed', 'incomplete') else 0,
        offline_minutes=offline if status in ('completed', 'incomplete') else 0,
        idle_minutes=idle, active_minutes=tracked - offline - idle if status in ('completed', 'incomplete') else 0,
        idle_tracking=bool(idle), inactive_periods=periods if status in ('completed', 'incomplete') else 0,
        inactive_minutes=longest if periods else 0, longest_inactive_minutes=longest if periods else 0,
    )


class PeriodTests(TestCase):
    ref = date(2026, 12, 9)  # a Wednesday

    def test_periods(self):
        self.assertEqual(resolve_period('day', self.ref)[:2], (self.ref, self.ref))
        self.assertEqual(resolve_period('week', self.ref)[:2], (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual(resolve_period('month', date(2026, 2, 10))[:2], (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(resolve_period('quarter', self.ref)[:2], (date(2026, 10, 1), date(2026, 12, 31)))
        self.assertEqual(resolve_period('quarter', date(2026, 5, 2))[:2], (date(2026, 4, 1), date(2026, 6, 30)))
        self.assertEqual(resolve_period('year', self.ref)[:2], (date(2026, 1, 1), date(2026, 12, 31)))
        self.assertEqual(
            resolve_period('custom', start=date(2026, 11, 20), end=date(2026, 12, 5))[:2],
            (date(2026, 11, 20), date(2026, 12, 5)),
        )

    def test_bad_custom_range(self):
        with self.assertRaises(ValueError):
            resolve_period('custom', start=date(2026, 12, 5), end=date(2026, 12, 1))
        with self.assertRaises(ValueError):
            resolve_period('custom', start=date(2023, 1, 1), end=date(2026, 1, 1))
        with self.assertRaises(ValueError):
            resolve_period('fortnight', self.ref)


class BuildReportTests(TestCase):
    def setUp(self):
        self.day_shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.night_shift = Shift.objects.create(name='Night Shift', start_time_ist=time(19), end_time_ist=time(4))
        self.asha = make_employee('E1', 'Asha Rao', self.day_shift, core='06TMP')
        self.ravi = make_employee('E2', 'Ravi Kumar', self.night_shift, core='06TMP')
        self.meena = make_employee('E3', 'Meena Shah', self.day_shift, core='07FIN')
        for day in (7, 8):
            make_day(self.asha, date(2026, 12, day), offline=60, idle=30)
            make_day(self.ravi, date(2026, 12, day), offline=120, periods=2, longest=90)
            make_day(self.meena, date(2026, 12, day), status='no_device')
        make_day(self.asha, date(2026, 12, 12), status='day_off')
        make_day(self.asha, date(2026, 11, 30))  # outside the week
        ShiftInactivityAlert.objects.create(
            employee=self.asha, shift_name='Day Shift', shift_start=ist(7, 10, 30), shift_end=ist(7, 19, 30),
            inactive_since=ist(7, 12), resolved_at=ist(7, 13), reason='idle',
        )

    def week(self, group_by, **filters):
        return build_report(group_by, date(2026, 12, 7), date(2026, 12, 13), **filters)

    def test_employee_wise(self):
        report = self.week('employee')
        rows = {row['label']: row for row in report['groups']}
        self.assertEqual(set(rows), {'Asha Rao', 'Ravi Kumar', 'Meena Shah'})
        asha = rows['Asha Rao']
        self.assertEqual((asha['shift_days'], asha['tracked_days'], asha['days_off']), (2, 2, 1))
        self.assertEqual(asha['tracked_hours'], 18.0)
        self.assertEqual(asha['offline_hours'], 2.0)
        self.assertEqual(asha['idle_hours'], 1.0)
        self.assertEqual(asha['active_hours'], 15.0)
        self.assertEqual(asha['active_pct'], 83.3)
        self.assertEqual((asha['alerts_idle'], asha['alerts_offline']), (1, 0))
        self.assertEqual(asha['core_process'], 'Technology Management Process')
        meena = rows['Meena Shah']
        self.assertEqual((meena['no_device_days'], meena['tracked_days'], meena['active_pct']), (2, 0, None))
        self.assertEqual(len(report['days']), 7)
        self.assertEqual(report['totals']['employees'], 3)

    def test_completed_and_incomplete_days(self):
        make_day(self.meena, date(2026, 12, 9), status='incomplete', offline=200)
        report = self.week('employee')
        rows = {row['label']: row for row in report['groups']}
        self.assertEqual((rows['Asha Rao']['completed_days'], rows['Asha Rao']['incomplete_days']), (2, 0))
        self.assertEqual((rows['Meena Shah']['completed_days'], rows['Meena Shah']['incomplete_days']), (0, 1))
        self.assertEqual(rows['Meena Shah']['tracked_days'], 1)
        labels = {d['employee_name']: d['status_label'] for d in report['days'] if d['date'] == '2026-12-09'}
        self.assertEqual(labels, {'Meena Shah': 'Shift incomplete'})

    def test_core_process_wise(self):
        rows = {row['key']: row for row in self.week('core_process')['groups']}
        self.assertEqual(rows['06TMP']['employees'], 2)
        self.assertEqual(rows['06TMP']['tracked_hours'], 36.0)
        self.assertEqual(rows['06TMP']['inactive_periods'], 6)
        self.assertEqual(rows['07FIN']['label'], 'Finance Process')

    def test_shift_wise_with_filters(self):
        rows = {row['label']: row for row in self.week('shift')['groups']}
        self.assertEqual(rows['Night Shift']['offline_hours'], 4.0)
        self.assertEqual(rows['Day Shift']['employees'], 2)

        filtered = self.week('shift', core_processes=['07FIN'])
        self.assertEqual([row['label'] for row in filtered['groups']], ['Day Shift'])
        self.assertEqual(filtered['groups'][0]['employees'], 1)

        only_ravi = self.week('employee', employee_ids=[self.ravi.id])
        self.assertEqual([row['label'] for row in only_ravi['groups']], ['Ravi Kumar'])
        self.assertEqual(only_ravi['totals']['alerts_idle'], 0)


class RecordingTests(TestCase):
    def setUp(self):
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = make_employee('E1', 'Asha Rao', shift, serial='SER123')
        self.client = FakeClient(
            [raw_device('dev-1', 'SER123', online=True)],
            {'dev-1': [log_row(ist(9, 10, 40), '1'), log_row(ist(9, 12, 0), '0'), log_row(ist(9, 13, 0), '1')]},
        )

    def test_record_day_saves_finished_shift(self):
        # Not until the day's 24-hour frame (03:00-03:00) is over, so after-shift work is complete.
        self.assertEqual(record_day(date(2026, 12, 9), self.client, now=ist(9, 21)), 0)
        self.assertEqual(record_day(date(2026, 12, 9), self.client, now=ist(10, 4)), 1)
        day = ShiftActivityDay.objects.get()
        self.assertEqual((day.status, day.offline_minutes, day.inactive_periods), ('incomplete', 70.0, 1))
        self.assertEqual(day.core_process_name, 'Technology Management Process')
        # Re-recording updates the same row.
        record_day(date(2026, 12, 9), self.client, now=ist(10, 5))
        self.assertEqual(ShiftActivityDay.objects.count(), 1)

    def test_shift_in_progress_is_not_recorded(self):
        self.assertEqual(record_day(date(2026, 12, 9), self.client, now=ist(9, 15)), 0)
        self.assertFalse(ShiftActivityDay.objects.exists())

    def test_pending_days_fill_the_last_week(self):
        saved = record_pending_days(self.client, now=ist(10, 9))  # Thursday morning
        # 3rd-9th Dec (seven days back), Sat/Sun recorded as days off; the 10th's shift has not ended.
        self.assertEqual(saved, 7)
        self.assertEqual(ShiftActivityDay.objects.filter(status='day_off').count(), 2)
        self.assertEqual(record_pending_days(self.client, now=ist(10, 9)), 0)


class ReportApiTests(APITestCase):
    def setUp(self):
        user = User.objects.create_user(email='hr@example.com', password='password', full_name='HR', role='hr')
        self.client.force_authenticate(user)
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = make_employee('E1', 'Asha & Co', shift)
        make_day(self.employee, date(2026, 12, 8))
        self.url = reverse('shift-activity-generate-report')

    def test_json_preview(self):
        response = self.client.get(self.url, {'group_by': 'employee', 'period': 'week', 'date': '2026-12-09'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['period']['start'], '2026-12-07')
        self.assertEqual(response.data['groups'][0]['label'], 'Asha & Co')
        self.assertEqual(response.data['day_count'], 1)
        self.assertNotIn('days', response.data)

    def test_excel(self):
        response = self.client.get(self.url, {'group_by': 'shift', 'period': 'month', 'date': '2026-12-01', 'file': 'xlsx'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('.xlsx', response['Content-Disposition'])
        workbook = load_workbook(BytesIO(response.content))
        self.assertEqual(workbook.sheetnames, ['Summary', 'Daily detail', 'Alerts'])
        values = [cell.value for row in workbook['Summary'].iter_rows() for cell in row]
        self.assertIn('Day Shift', values)
        self.assertIn('Total', values)
        self.assertEqual(workbook['Daily detail']['C2'].value, 'Asha & Co')

    def test_pdf(self):
        response = self.client.get(self.url, {
            'group_by': 'core_process', 'period': 'custom', 'start': '2026-12-01', 'end': '2026-12-31',
            'employee': self.employee.id, 'file': 'pdf',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_bad_period(self):
        response = self.client.get(self.url, {'period': 'custom', 'start': '2026-12-05', 'end': '2026-12-01'})
        self.assertEqual(response.status_code, 400)

    def test_options(self):
        response = self.client.get(reverse('shift-activity-report-options'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['employees'][0]['name'], 'Asha & Co')
        self.assertIn('Day Shift', response.data['shifts'])
        self.assertEqual(response.data['first_recorded_date'], '2026-12-08')

    def test_employee_role_refused(self):
        viewer = User.objects.create_user(email='e@example.com', password='password', full_name='E', role='employee')
        self.client.force_authenticate(viewer)
        self.assertEqual(self.client.get(self.url).status_code, 403)


class RecordIfDueTests(TestCase):
    def test_skips_without_suremdm(self):
        with patch('apps.integrations.shift_activity.get_configured_client', return_value=None):
            self.assertIsNone(shift_reports.record_pending_if_due())


class OutsideShiftTests(TestCase):
    """Day shift 10:30-19:30 IST, so its 24-hour frame is 03:00-03:00."""

    def setUp(self):
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = make_employee('E1', 'Asha Rao', shift, serial='SER123')

    def run_report(self, day, logs, now, online=False):
        client = FakeClient([raw_device('dev-1', 'SER123', online)], {'dev-1': logs})
        return shift_activity.shift_activity_report(day, client, now=now)[0]

    def test_frame(self):
        start, end = shift_activity.shift_frame(ist(9, 10, 30), ist(9, 19, 30))
        self.assertEqual((start, end), (ist(9, 3), ist(10, 3)))
        night = shift_activity.shift_frame(ist(9, 19), ist(10, 4))  # 9 h overnight
        self.assertEqual(night, (ist(9, 11, 30), ist(10, 11, 30)))

    def test_work_before_and_after_shift(self):
        logs = [
            log_row(ist(9, 9, 0), '1'),    # online 09:00, 1 h 30 m before the shift
            log_row(ist(9, 21, 0), '0'),   # offline 21:00, 1 h 30 m after it
            log_row(ist(9, 23, 0), '1'),   # back 23:00-23:45
            log_row(ist(9, 23, 45), '0'),
        ]
        row = self.run_report(date(2026, 12, 9), logs, now=ist(10, 4))
        outside = row['outside']
        self.assertEqual(row['status'], 'completed')
        self.assertEqual(row['offline_minutes'], 0)
        self.assertEqual(outside['before_active_minutes'], 90.0)
        self.assertEqual(outside['after_active_minutes'], 90.0 + 45.0)
        self.assertEqual(outside['active_minutes'], 225.0)
        self.assertEqual(outside['inactive_minutes'], 15 * 60 - 225.0)
        self.assertEqual([p['part'] for p in outside['active_periods']], ['before', 'after', 'after'])
        self.assertTrue(row['worked_outside'])
        self.assertFalse(outside['active_measured'])

    def test_idle_outside_shift_is_not_work(self):
        # Online all evening, but the idle reporter shows no input after 19:30.
        logs = [log_row(ist(9, 10, 15), '1')]
        for minute in range(5, 60 * 7 + 35, 5):  # readings every 5 minutes until 03:00
            moment = ist(9, 19, 30) + timedelta(minutes=minute)
            DeviceIdleReport.objects.create(
                serial_number='ser123', idle_seconds=minute * 60, reported_at=moment,
                last_input_at=ist(9, 19, 30),
            )
        row = self.run_report(date(2026, 12, 9), logs, now=ist(10, 4))
        self.assertTrue(row['outside']['active_measured'])
        self.assertEqual(row['outside']['after_active_minutes'], 0)
        self.assertEqual(row['outside']['before_active_minutes'], 15.0)  # 10:15-10:30
        self.assertFalse(row['worked_outside'])

    def test_weekend_work_is_tracked(self):
        logs = [log_row(ist(12, 14, 0), '1'), log_row(ist(12, 16, 30), '0')]  # Saturday
        row = self.run_report(date(2026, 12, 12), logs, now=ist(13, 4))
        self.assertEqual(row['status'], 'day_off')
        self.assertEqual(row['tracked_minutes'], 0)
        self.assertEqual(row['outside']['active_minutes'], 150.0)
        self.assertEqual(row['outside']['active_periods'][0]['part'], 'day_off')
        self.assertTrue(row['worked_outside'])

    def test_recorded_and_reported(self):
        logs = [log_row(ist(9, 9, 0), '1'), log_row(ist(9, 21, 0), '0')]
        client = FakeClient([raw_device('dev-1', 'SER123', False)], {'dev-1': logs})
        record_day(date(2026, 12, 9), client, now=ist(10, 4))
        saturday = FakeClient([raw_device('dev-1', 'SER123', False)], {'dev-1': [log_row(ist(12, 14), '1'), log_row(ist(12, 15), '0')]})
        record_day(date(2026, 12, 12), saturday, now=ist(13, 4))

        day = ShiftActivityDay.objects.get(date=date(2026, 12, 9))
        self.assertEqual((day.outside_before_active_minutes, day.outside_after_active_minutes), (90.0, 90.0))
        self.assertTrue(day.worked_outside)

        report = build_report('employee', date(2026, 12, 7), date(2026, 12, 13))
        totals = report['groups'][0]
        self.assertEqual(totals['outside_active_hours'], 4.0)
        self.assertEqual(totals['outside_active_text'], '4 h 00 m')
        self.assertEqual((totals['days_worked_outside'], totals['days_off_worked']), (2, 1))
        notes = {d['date']: d['outside_note'] for d in report['days']}
        self.assertEqual(
            notes['2026-12-09'],
            'Online 3 h 00 m, inactive 12 h 00 m outside shift (before shift 1 h 30 m, after shift 1 h 30 m)',
        )
        self.assertEqual(notes['2026-12-12'], 'Online 1 h 00 m, inactive 23 h 00 m on a non-shift day')
