from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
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
        self.assertEqual(row['employee']['alias_name'], '')
        self.assertEqual(row['status'], 'incomplete')  # under 8 active hours
        self.assertEqual(row['offline_minutes'], 70.0)  # 10:30-10:40 and 12:00-13:00
        self.assertEqual(len(row['inactive_periods']), 1)
        self.assertEqual(row['inactive_periods'][0]['minutes'], 60.0)


class ShiftWeekdayTests(TestCase):
    """Dec 2026: the 11th is a Friday, the 12th Saturday, the 13th Sunday."""

    def setUp(self):
        self.shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = Employee.objects.create(
            employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com', shift=self.shift,
        )
        laptop_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id='LAP-1', serial_number='SER123', asset_type=laptop_type, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=self.employee, assigned_date='2026-12-01', status='active')

    def client_for(self, logs):
        return FakeClient([raw_device('dev-1', 'SER123', online=False)], {'dev-1': logs})

    def test_default_is_monday_to_friday(self):
        self.assertEqual(self.employee.shift_weekdays, [0, 1, 2, 3, 4])

    def test_weekend_not_alerted_by_default(self):
        for day in (12, 13):
            summary = run_inactivity_check(now=ist(day, 12, 40), client=self.client_for([log_row(ist(day, 10, 40), '0')]))
            self.assertEqual(summary['on_shift'], 0)
        self.assertFalse(ShiftInactivityAlert.objects.exists())

    def test_weekday_still_alerted(self):
        summary = run_inactivity_check(now=ist(11, 12, 40), client=self.client_for([log_row(ist(11, 10, 40), '0')]))
        self.assertEqual(summary['opened'], 1)

    def test_saturday_enabled_employee_is_tracked_on_saturday(self):
        self.employee.shift_weekdays = [0, 1, 2, 3, 4, 5]
        self.employee.save()
        summary = run_inactivity_check(now=ist(12, 12, 40), client=self.client_for([log_row(ist(12, 10, 40), '0')]))
        self.assertEqual(summary['opened'], 1)
        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual((alert.shift_start, alert.shift_end), (ist(12, 10, 30), ist(12, 19, 30)))
        # Sunday is still off.
        summary = run_inactivity_check(now=ist(13, 12, 40), client=self.client_for([log_row(ist(13, 10, 40), '0')]))
        self.assertEqual(summary['on_shift'], 0)

    def test_friday_overnight_shift_runs_into_saturday(self):
        self.employee.shift = Shift.objects.create(name='Night', start_time_ist=time(19), end_time_ist=time(4))
        self.employee.save()
        self.assertEqual(shift_window_at(self.employee.shift, ist(12, 2), [0, 1, 2, 3, 4]), (ist(11, 19), ist(12, 4)))
        self.assertIsNone(shift_window_at(self.employee.shift, ist(12, 20), [0, 1, 2, 3, 4]))
        self.assertIsNone(shift_window_at(self.employee.shift, ist(13, 2), [0, 1, 2, 3, 4]))

    def test_report_marks_weekend_as_not_a_shift_day(self):
        logs = [log_row(ist(12, 10, 40), '0')]
        rows = shift_activity.shift_activity_report(ist(12, 0).date(), self.client_for(logs), now=ist(12, 21))
        row = rows[0]
        self.assertEqual(row['status'], 'day_off')
        self.assertEqual((row['tracked_minutes'], row['offline_minutes'], row['inactive_periods']), (0, 0, []))
        self.assertEqual(row['shift']['weekdays'], [0, 1, 2, 3, 4])

    def test_report_tracks_saturday_when_enabled(self):
        self.employee.shift_weekdays = [0, 1, 2, 3, 4, 5]
        self.employee.save()
        logs = [log_row(ist(12, 10, 40), '1'), log_row(ist(12, 12, 0), '0'), log_row(ist(12, 13, 0), '1')]
        rows = shift_activity.shift_activity_report(ist(12, 0).date(), self.client_for(logs), now=ist(12, 21))
        row = rows[0]
        self.assertEqual(row['status'], 'incomplete')  # under 8 active hours
        self.assertEqual(row['offline_minutes'], 70.0)
        self.assertEqual(len(row['inactive_periods']), 1)

    def test_open_alert_closes_when_day_is_not_tracked(self):
        ShiftInactivityAlert.objects.create(
            employee=self.employee, shift_name='Day Shift',
            shift_start=ist(12, 10, 30), shift_end=ist(12, 19, 30), inactive_since=ist(12, 11),
        )
        run_inactivity_check(now=ist(12, 12, 40), client=self.client_for([]))
        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual(alert.resolution, ShiftInactivityAlert.RESOLVED_NO_LONGER_TRACKED)


class EmployeeShiftWeekdaysApiTests(APITestCase):
    def setUp(self):
        user = User.objects.create_user(email='admin@example.com', password='password', full_name='Admin', role='super_admin')
        self.client.force_authenticate(user)
        self.employee = Employee.objects.create(employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com')

    def test_update_and_validate_weekdays(self):
        url = reverse('employee-detail', args=[self.employee.id])
        response = self.client.patch(url, {'shift_weekdays': [5, 0, 1, 1]}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['shift_weekdays'], [0, 1, 5])
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.shift_weekdays, [0, 1, 5])

        response = self.client.patch(url, {'shift_weekdays': [7]}, format='json')
        self.assertEqual(response.status_code, 400)


def idle_reading(reported_at, idle_minutes, serial='ser123'):
    from apps.integrations.models import DeviceIdleReport

    return DeviceIdleReport.objects.create(
        serial_number=serial,
        device_name='pc-ser123',
        idle_seconds=int(idle_minutes * 60),
        reported_at=reported_at,
        last_input_at=reported_at - timedelta(minutes=idle_minutes),
    )


class PeriodMathTests(TestCase):
    def test_union_merges_overlaps(self):
        from apps.integrations.shift_activity import union_periods

        periods = [(ist(9, 11), ist(9, 12)), (ist(9, 10), ist(9, 11, 30)), (ist(9, 13), ist(9, 14))]
        self.assertEqual(union_periods(periods), [(ist(9, 10), ist(9, 12)), (ist(9, 13), ist(9, 14))])

    def test_subtract(self):
        from apps.integrations.shift_activity import subtract_periods

        result = subtract_periods([(ist(9, 10), ist(9, 14))], [(ist(9, 11), ist(9, 12)), (ist(9, 13), ist(9, 15))])
        self.assertEqual(result, [(ist(9, 10), ist(9, 11)), (ist(9, 12), ist(9, 13))])

    def test_idle_periods_from_readings(self):
        from apps.integrations.shift_activity import idle_periods

        # Three 5-minute readings of one idle stretch that began at 11:00.
        readings = [idle_reading(ist(9, 11, m), m) for m in (10, 15, 20)]
        self.assertEqual(idle_periods(readings, ist(9, 10), ist(9, 19)), [(ist(9, 11), ist(9, 11, 20))])
        self.assertEqual(
            idle_periods(readings, ist(9, 10), ist(9, 19), extend_to=ist(9, 11, 24)),
            [(ist(9, 11), ist(9, 11, 24))],
        )


@override_settings(DEVICE_ACTIVITY_TOKEN='secret-token')
class DeviceActivityEndpointTests(APITestCase):
    url = '/api/integrations/device-activity/'

    def post(self, body, token='secret-token'):
        return self.client.post(self.url, body, format='json', HTTP_X_DEVICE_TOKEN=token)

    def test_stores_reading(self):
        from apps.integrations.models import DeviceIdleReport

        with patch('apps.integrations.views_device_activity.timezone.now', return_value=ist(9, 12)):
            response = self.post({'serial_number': ' SER123 ', 'device_name': 'PC-1', 'windows_user': 'CORP\\asha', 'idle_seconds': 600})
        self.assertEqual(response.status_code, 204)
        reading = DeviceIdleReport.objects.get()
        self.assertEqual((reading.serial_number, reading.device_name), ('ser123', 'pc-1'))
        self.assertEqual(reading.last_input_at, ist(9, 11, 50))

    def test_wrong_token_refused(self):
        self.assertEqual(self.post({'serial_number': 'x', 'idle_seconds': 1}, token='nope').status_code, 403)

    def test_bad_body_refused(self):
        self.assertEqual(self.post({'idle_seconds': 5}).status_code, 400)
        self.assertEqual(self.post({'serial_number': 'x', 'idle_seconds': -1}).status_code, 400)

    @override_settings(DEVICE_ACTIVITY_TOKEN='')
    def test_not_configured(self):
        self.assertEqual(self.post({'serial_number': 'x', 'idle_seconds': 1}, token='').status_code, 503)


class IdleAlertTests(TestCase):
    def setUp(self):
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = Employee.objects.create(
            employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com', shift=shift,
        )
        laptop_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id='LAP-1', serial_number='SER123', asset_type=laptop_type, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=self.employee, assigned_date='2026-12-01', status='active')

    def check(self, now, online=True):
        client = FakeClient([raw_device('dev-1', 'SER123', online)], {'dev-1': [log_row(ist(9, 10, 0), '1')]})
        return run_inactivity_check(now=now, client=client)

    def test_online_but_idle_opens_idle_alert(self):
        idle_reading(ist(9, 12, 38), 38)  # last input 12:00
        summary = self.check(ist(9, 12, 40))
        self.assertEqual(summary['opened'], 1)
        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual((alert.reason, alert.inactive_since), ('idle', ist(9, 12)))

    def test_short_idle_does_not_alert(self):
        idle_reading(ist(9, 12, 38), 10)
        self.check(ist(9, 12, 40))
        self.assertFalse(ShiftInactivityAlert.objects.exists())

    def test_stale_reading_is_not_idle(self):
        idle_reading(ist(9, 12, 0), 60)  # the reporter stopped 40 minutes ago
        self.check(ist(9, 12, 40))
        self.assertFalse(ShiftInactivityAlert.objects.exists())

    def test_no_reporter_keeps_offline_only_behaviour(self):
        self.check(ist(9, 12, 40))
        self.assertFalse(ShiftInactivityAlert.objects.exists())

    def test_idle_alert_resolves_on_input(self):
        idle_reading(ist(9, 12, 38), 38)
        self.check(ist(9, 12, 40))
        idle_reading(ist(9, 12, 43), 0.5)
        self.check(ist(9, 12, 45))
        alert = ShiftInactivityAlert.objects.get()
        self.assertEqual(alert.resolution, ShiftInactivityAlert.RESOLVED_ACTIVITY_RESUMED)

    def test_old_readings_are_pruned(self):
        from apps.integrations.models import DeviceIdleReport

        idle_reading(ist(9, 12) - timedelta(days=60), 1)
        self.check(ist(9, 12, 40))
        self.assertFalse(DeviceIdleReport.objects.exists())


class IdleReportTests(TestCase):
    def setUp(self):
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.employee = Employee.objects.create(
            employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com', shift=shift,
        )
        laptop_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id='LAP-1', serial_number='SER123', asset_type=laptop_type, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=self.employee, assigned_date='2026-12-01', status='active')

    def report(self, now, online, logs):
        client = FakeClient([raw_device('dev-1', 'SER123', online)], {'dev-1': logs})
        return shift_activity.shift_activity_report(ist(9, 0).date(), client, now=now)[0]

    def test_completed_shift_with_idle_and_offline(self):
        logs = [log_row(ist(9, 10, 0), '1'), log_row(ist(9, 15, 0), '0'), log_row(ist(9, 16, 0), '1')]
        # Idle 12:00-12:45 and 14:15-14:30; asleep 15:00-16:00.
        for minute in (15, 30, 45):
            idle_reading(ist(9, 12, minute), minute)
        idle_reading(ist(9, 14, 30), 15)
        row = self.report(ist(9, 21), online=True, logs=logs)

        self.assertTrue(row['idle_tracking'])
        self.assertEqual(row['status'], 'incomplete')  # under 8 active hours
        self.assertEqual(row['offline_minutes'], 60.0)
        self.assertEqual(row['idle_minutes'], 45.0 + 15.0)
        self.assertEqual(row['active_minutes'], 540.0 - 60.0 - 60.0)
        reasons = [(p['minutes'], p['reason']) for p in row['inactive_periods']]
        self.assertEqual(reasons, [(45.0, 'idle'), (60.0, 'offline')])

    def test_idle_running_into_sleep_is_one_stretch(self):
        logs = [log_row(ist(9, 10, 0), '1'), log_row(ist(9, 15, 0), '0'), log_row(ist(9, 16, 0), '1')]
        idle_reading(ist(9, 14, 59), 19)  # last input 14:40, asleep at 15:00
        row = self.report(ist(9, 21), online=True, logs=logs)
        self.assertEqual([(p['minutes'], p['reason']) for p in row['inactive_periods']], [(80.0, 'offline_and_idle')])

    def test_currently_idle(self):
        logs = [log_row(ist(9, 10, 0), '1')]
        idle_reading(ist(9, 12, 38), 38)
        row = self.report(ist(9, 12, 40), online=True, logs=logs)
        self.assertEqual(row['status'], 'idle')
        self.assertEqual(row['inactive_since'], ist(9, 12).isoformat())
        self.assertTrue(row['inactive_periods'][0]['ongoing'])

    def test_without_reporter_idle_is_not_tracked(self):
        row = self.report(ist(9, 21), online=True, logs=[log_row(ist(9, 10, 0), '1')])
        self.assertFalse(row['idle_tracking'])
        self.assertEqual((row['idle_minutes'], row['active_minutes']), (0, 540.0))


class ShiftCompletionTests(TestCase):
    def test_eight_active_hours_completes_a_shift(self):
        from apps.integrations.shift_activity import finished_shift_status

        self.assertEqual(finished_shift_status(480), 'completed')
        self.assertEqual(finished_shift_status(479.9), 'incomplete')
        self.assertEqual(finished_shift_status(0), 'incomplete')

    @override_settings(SHIFT_REQUIRED_ACTIVE_HOURS=7)
    def test_required_hours_setting(self):
        from apps.integrations.shift_activity import finished_shift_status

        self.assertEqual(finished_shift_status(420), 'completed')

    def test_full_day_online_is_completed(self):
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        employee = Employee.objects.create(
            employee_id='EMP1', full_name='Asha Rao', official_email='asha@example.com', shift=shift,
        )
        laptop_type = AssetType.objects.create(name='Laptop', asset_type='hardware')
        asset = Asset.objects.create(asset_id='LAP-1', serial_number='SER123', asset_type=laptop_type, status='assigned')
        AssetAllocation.objects.create(asset=asset, employee=employee, assigned_date='2026-12-01', status='active')
        # Offline 12:00-12:55: 8 h 05 m active out of 9 h.
        logs = [log_row(ist(9, 10, 0), '1'), log_row(ist(9, 12, 0), '0'), log_row(ist(9, 12, 55), '1')]
        client = FakeClient([raw_device('dev-1', 'SER123', True)], {'dev-1': logs})
        row = shift_activity.shift_activity_report(ist(9, 0).date(), client, now=ist(9, 21))[0]
        self.assertEqual((row['active_minutes'], row['status']), (485.0, 'completed'))
