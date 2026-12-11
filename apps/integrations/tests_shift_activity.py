from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.allocation.models import AssetAllocation
from apps.employees.models import Employee
from apps.integrations import shift_activity
from apps.integrations.models import ShiftInactivityAlert
from apps.integrations.shift_activity import (
    IST,
    intersect_periods,
    offline_periods,
    run_inactivity_check,
    shift_window_at,
    shift_window_for_date,
)
from apps.inventory.models import Asset, AssetType
from apps.organisations.models import Shift
from apps.users.models import User


def ist(day, hh, mm=0):
    return datetime(2026, 12, day, hh, mm, tzinfo=IST)


def log_row(moment, message):
    return {'Time': moment.astimezone(IST).isoformat(), 'Message': message}


class FakeClient:
    """Stands in for SureMDMClient: one device list, per-device log rows."""

    def __init__(self, devices, logs):
        self.devices = devices
        self.logs = logs

    def list_devices(self, limit=50, group_id='AllDevices'):
        return self.devices

    def device_log(self, device_id, from_date, to_date, log_type='1'):
        return self.logs.get(device_id, [])


def raw_device(device_id, serial, online, last_seen=''):
    return {
        'DeviceID': device_id,
        'DeviceName': f'PC-{serial}',
        'SerialNumber': serial,
        'ConnectionStatus': 'Online' if online else 'Offline',
        'LastTimeStamp': last_seen,
    }


class ShiftWindowTests(TestCase):
    def test_day_shift(self):
        shift = Shift(name='Day', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        start, end = shift_window_for_date(shift, ist(9, 0).date())
        self.assertEqual((start, end), (ist(9, 10, 30), ist(9, 19, 30)))
        self.assertEqual(shift_window_at(shift, ist(9, 12)), (start, end))
        self.assertIsNone(shift_window_at(shift, ist(9, 20)))

    def test_overnight_shift_belongs_to_the_day_it_started(self):
        shift = Shift(name='Night', start_time_ist=time(19), end_time_ist=time(4))
        self.assertEqual(shift_window_at(shift, ist(10, 2)), (ist(9, 19), ist(10, 4)))
        self.assertEqual(shift_window_at(shift, ist(9, 23)), (ist(9, 19), ist(10, 4)))
        self.assertIsNone(shift_window_at(shift, ist(10, 5)))

    def test_shift_ending_at_midnight(self):
        shift = Shift(name='Afternoon', start_time_ist=time(15), end_time_ist=time(0))
        self.assertEqual(shift_window_at(shift, ist(9, 23, 59)), (ist(9, 15), ist(10, 0)))


class OfflinePeriodTests(TestCase):
    def test_state_before_window_comes_from_last_earlier_event(self):
        events = [(ist(9, 8), True), (ist(9, 11), False), (ist(9, 12), True)]
        self.assertEqual(offline_periods(events, ist(9, 10), ist(9, 13)), [(ist(9, 11), ist(9, 12))])

    def test_no_events_means_offline_all_window(self):
        self.assertEqual(offline_periods([], ist(9, 10), ist(9, 13)), [(ist(9, 10), ist(9, 13))])

    def test_first_event_offline_implies_online_before(self):
        events = [(ist(9, 11), False)]
        self.assertEqual(offline_periods(events, ist(9, 10), ist(9, 13)), [(ist(9, 11), ist(9, 13))])

    def test_checkin_counts_as_online(self):
        events = [(ist(9, 11), False), (ist(9, 12), True)]  # '2' check-ins parse to True
        self.assertEqual(offline_periods(events, ist(9, 10), ist(9, 13)), [(ist(9, 11), ist(9, 12))])

    def test_intersection_requires_every_device_offline(self):
        laptop = [(ist(9, 10), ist(9, 12))]
        desktop = [(ist(9, 11), ist(9, 13))]
        self.assertEqual(intersect_periods([laptop, desktop]), [(ist(9, 11), ist(9, 12))])


class InactivityCheckTests(TestCase):
    def setUp(self):
        self.shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = Employee.objects.create(
            employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com', shift=self.shift,
        )
        laptop_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id='LAP-1', serial_number='SER123', asset_type=laptop_type, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=self.employee, assigned_date='2026-12-01', status='active')

    def check(self, now, online, logs):
        client = FakeClient([raw_device('dev-1', 'SER123', online)], {'dev-1': logs})
        return run_inactivity_check(now=now, client=client)

    def test_offline_over_30_minutes_in_shift_opens_alert(self):
        logs = [log_row(ist(9, 10, 40), '1'), log_row(ist(9, 12, 5), '0')]
        summary = self.check(ist(9, 12, 40), online=False, logs=logs)

        self.assertEqual(summary['opened'], 1)
        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual(alert.inactive_since, ist(9, 12, 5))
        self.assertEqual(alert.shift_name, 'Day Shift')
        self.assertIsNone(alert.resolved_at)

    def test_offline_under_30_minutes_does_not_alert(self):
        logs = [log_row(ist(9, 10, 40), '1'), log_row(ist(9, 12, 20), '0')]
        self.check(ist(9, 12, 40), online=False, logs=logs)
        self.assertFalse(ShiftInactivityAlert.objects.exists())

    def test_offline_before_shift_counts_from_shift_start(self):
        logs = [log_row(ist(8, 22), '0')]
        self.check(ist(9, 11, 15), online=False, logs=logs)
        self.assertEqual(ShiftInactivityAlert.objects.get().inactive_since, ist(9, 10, 30))

    def test_off_shift_is_not_tracked(self):
        self.check(ist(9, 21), online=False, logs=[log_row(ist(9, 19, 45), '0')])
        self.assertFalse(ShiftInactivityAlert.objects.exists())

    def test_alert_resolves_when_device_returns(self):
        logs = [log_row(ist(9, 10, 40), '1'), log_row(ist(9, 12, 5), '0')]
        self.check(ist(9, 12, 40), online=False, logs=logs)
        self.check(ist(9, 12, 45), online=True, logs=logs + [log_row(ist(9, 12, 44), '1')])

        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual(alert.resolution, ShiftInactivityAlert.RESOLVED_BACK_ONLINE)
        self.assertEqual(alert.resolved_at, ist(9, 12, 45))

    def test_repeat_check_does_not_duplicate(self):
        logs = [log_row(ist(9, 10, 40), '1'), log_row(ist(9, 12, 5), '0')]
        self.check(ist(9, 12, 40), online=False, logs=logs)
        self.check(ist(9, 12, 45), online=False, logs=logs)
        self.assertEqual(ShiftInactivityAlert.objects.count(), 1)

    def test_alert_resolves_at_shift_end(self):
        logs = [log_row(ist(9, 10, 40), '1'), log_row(ist(9, 18, 30), '0')]
        self.check(ist(9, 19, 10), online=False, logs=logs)
        self.check(ist(9, 20), online=False, logs=logs)

        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual(alert.resolution, ShiftInactivityAlert.RESOLVED_SHIFT_ENDED)
        self.assertEqual(alert.resolved_at, ist(9, 19, 30))

    def test_employee_without_shift_is_ignored(self):
        self.employee.shift = None
        self.employee.save()
        summary = self.check(ist(9, 12, 40), online=False, logs=[])
        self.assertEqual(summary['on_shift'], 0)
        self.assertFalse(ShiftInactivityAlert.objects.exists())


class ShiftActivityApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='admin@example.com', password='password', full_name='Admin', role='super_admin',
        )
        self.client.force_authenticate(self.user)
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = Employee.objects.create(
            employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com', shift=shift,
        )
        self.alert = ShiftInactivityAlert.objects.create(
            employee=self.employee,
            shift_name='Day Shift',
            shift_start=ist(9, 10, 30),
            shift_end=ist(9, 19, 30),
            inactive_since=ist(9, 12, 5),
        )

    def test_alerts_lists_open_alerts(self):
        with patch.object(shift_activity, 'get_configured_client', return_value=None):
            response = self.client.get(reverse('shift-activity-alerts'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'][0]['employee_name'], 'Asha Rao')
        self.assertEqual(response.data['threshold_minutes'], 30)

    def test_acknowledge(self):
        response = self.client.post(reverse('shift-activity-acknowledge', args=[self.alert.id]))
        self.assertEqual(response.status_code, 200)
        self.alert.refresh_from_db()
        self.assertEqual(self.alert.acknowledged_by, self.user)

    def test_plain_employee_role_is_refused(self):
        viewer = User.objects.create_user(email='e@example.com', password='password', full_name='E', role='employee')
        self.client.force_authenticate(viewer)
        response = self.client.get(reverse('shift-activity-alerts'))
        self.assertEqual(response.status_code, 403)

    def test_report_uses_device_log(self):
        laptop_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id='LAP-1', serial_number='SER123', asset_type=laptop_type, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=self.employee, assigned_date='2026-12-01', status='active')
        client = FakeClient(
            [raw_device('dev-1', 'SER123', online=True)],
            {'dev-1': [
                log_row(ist(9, 10, 40), '1'),
                log_row(ist(9, 12, 0), '0'),
                log_row(ist(9, 13, 0), '1'),
            ]},
        )
        with patch.object(shift_activity, 'get_configured_client', return_value=client), \
                patch('apps.integrations.shift_activity.timezone.now', return_value=ist(9, 21)):
            response = self.client.get(reverse('shift-activity-report'), {'date': '2026-12-09'})

        self.assertEqual(response.status_code, 200, response.data)
        row = response.data['results'][0]
        self.assertEqual(row['status'], 'completed')
        self.assertEqual(row['offline_minutes'], 70.0)  # 10:30-10:40 and 12:00-13:00
        self.assertEqual(len(row['inactive_periods']), 1)
        self.assertEqual(row['inactive_periods'][0]['minutes'], 60.0)
