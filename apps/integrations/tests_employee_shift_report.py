import zipfile
from datetime import date, time
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from apps.integrations.employee_shift_report import build_employee_reports, chart_buckets
from apps.integrations.employee_shift_report_export import build_download, to_pdf, to_xlsx
from apps.integrations.models import ShiftActivityDay, ShiftInactivityAlert
from apps.integrations.shift_reports import record_day
from apps.integrations.tests_shift_activity import FakeClient, ist, log_row, raw_device
from apps.integrations.tests_shift_reports import make_day, make_employee
from apps.organisations.models import Shift
from apps.users.models import User


def details(*stretches):
    return {
        'inactive_periods': [
            {'start': f'2026-12-09T{a}:00+05:30', 'end': f'2026-12-09T{b}:00+05:30', 'minutes': m, 'reason': r}
            for a, b, m, r in stretches
        ],
        'outside_periods': [],
    }


class EmployeeReportDataTests(TestCase):
    def setUp(self):
        self.shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.asha = make_employee('E1', 'Asha Rao', self.shift)
        self.asha.alias_name = 'Asha R'
        self.asha.save()
        # Mon 7th completed, Tue 8th incomplete, Wed 9th incomplete with stretch times, Thu 10th nothing,
        # Sat 12th a non-shift day with 2 h of work.
        make_day(self.asha, date(2026, 12, 7), offline=30)
        make_day(self.asha, date(2026, 12, 8), status='incomplete', offline=120, periods=2, longest=70)
        day = make_day(self.asha, date(2026, 12, 9), status='incomplete', offline=95, periods=4, longest=126)
        day.details = details(
            ('10:42', '11:30', 48, 'offline'),
            ('13:12', '15:18', 126, 'offline'),
            ('15:20', '16:46', 87, 'offline'),
            ('17:04', '18:40', 96, 'idle'),
        )
        day.save()
        saturday = make_day(self.asha, date(2026, 12, 12), status='day_off')
        saturday.outside_active_minutes = 120
        saturday.worked_outside = True
        saturday.save()
        ShiftInactivityAlert.objects.create(
            employee=self.asha, shift_name='Day Shift', shift_start=ist(9, 10, 30), shift_end=ist(9, 19, 30),
            inactive_since=ist(9, 12, 5), resolved_at=ist(9, 13, 10), reason='offline', resolution='back_online',
        )

    def report(self, start=date(2026, 12, 7), end=date(2026, 12, 13), **kwargs):
        return build_employee_reports(start, end, today=date(2026, 12, 13), **kwargs)

    def test_employee_information(self):
        report = self.report()[0]
        self.assertEqual(report['employee']['full_name'], 'Asha Rao')
        self.assertEqual(report['employee']['alias_name'], 'Asha R')
        self.assertEqual(report['employee']['employee_id'], 'E1')
        self.assertEqual(report['employee']['core_process'], 'Technology Management Process')
        self.assertEqual(report['employee']['shift'], 'Day Shift: 10:30–19:30 IST, Mon–Fri')
        self.assertEqual(report['period']['duration'], '7 Dec 2026 – 13 Dec 2026')

    def test_single_date_duration(self):
        report = self.report(date(2026, 12, 9), date(2026, 12, 9))[0]
        self.assertEqual(report['period']['duration'], '9 Dec 2026')
        self.assertTrue(report['period']['single_day'])
        self.assertEqual(len(report['days']), 1)

    def test_every_date_has_a_row(self):
        days = {row['date']: row for row in self.report()[0]['days']}
        self.assertEqual(len(days), 7)
        self.assertEqual(days['2026-12-07']['status_label'], 'Shift Completed')
        self.assertEqual(days['2026-12-08']['status_label'], 'Shift Incomplete')
        self.assertEqual(days['2026-12-10']['status_label'], 'No data')
        self.assertEqual(days['2026-12-12']['status_label'], 'Not a shift day')
        wednesday = days['2026-12-09']
        self.assertEqual((wednesday['active_minutes'], wednesday['inactive_minutes']), (445, 95))
        self.assertEqual(wednesday['stretch_text'].split('\n'), [
            '10:42 AM – 11:30 AM (48m, offline)',
            '1:12 PM – 3:18 PM (2h 6m, offline)',
            '3:20 PM – 4:46 PM (1h 27m, offline)',
            '5:04 PM – 6:40 PM (1h 36m, idle)',
        ])
        self.assertEqual(wednesday['alerts'], 1)
        # Without stored times, the count and longest break are shown instead.
        self.assertEqual(days['2026-12-08']['stretch_text'], '2 break(s), longest 1h 10m')
        self.assertEqual(days['2026-12-12']['outside_text'], 'Online 2 h 00 m on a non-shift day')

    def test_totals_and_summary(self):
        report = self.report()[0]
        t = report['totals']
        self.assertEqual((t['shift_days'], t['tracked_days'], t['completed'], t['incomplete']), (3, 3, 1, 2))
        self.assertEqual((t['days_off'], t['no_data_days']), (1, 3))  # 10th, 11th and 13th
        self.assertEqual(t['active_minutes'], 510 + 420 + 445)
        self.assertEqual(t['inactive_minutes'], 30 + 120 + 95)
        self.assertEqual(t['active_pct'], round(1375 / 1620 * 100))
        self.assertEqual((t['days_worked_outside'], t['days_off_worked']), (1, 1))
        self.assertEqual(t['best_day']['date'], '2026-12-07')
        self.assertEqual(t['worst_day']['date'], '2026-12-08')
        self.assertEqual([w['weekday'] for w in t['by_weekday']], ['Monday', 'Tuesday', 'Wednesday'])
        text = ' '.join(report['summary'])
        self.assertIn('Asha Rao had 3 scheduled shift day(s)', text)
        self.assertIn('1 shift(s) were completed with at least 8 active hours; 2 fell short', text)
        self.assertEqual(len(report['alerts']), 1)

    def test_filters_and_explicit_employee_without_data(self):
        ravi = make_employee('E2', 'Ravi Kumar', self.shift, core='07FIN')
        make_day(ravi, date(2026, 12, 7))
        self.assertEqual([r['employee']['full_name'] for r in self.report()], ['Asha Rao', 'Ravi Kumar'])
        self.assertEqual([r['employee']['full_name'] for r in self.report(core_processes=['07FIN'])], ['Ravi Kumar'])
        nobody = make_employee('E3', 'Meena Shah', self.shift)
        report = self.report(employee_ids=[nobody.id])[0]
        self.assertEqual(report['totals']['tracked_days'], 0)
        self.assertEqual(report['summary'], ['No shift activity was recorded for Meena Shah in this period.'])

    def test_future_days_are_not_listed(self):
        report = build_employee_reports(date(2026, 12, 1), date(2026, 12, 31), today=date(2026, 12, 13))[0]
        self.assertEqual(report['days'][-1]['date'], '2026-12-13')

    def test_chart_buckets(self):
        rows = self.report()[0]['days']
        unit, buckets = chart_buckets(rows)
        self.assertEqual((unit, len(buckets)), ('day', 7))
        self.assertEqual(buckets[0]['label'], '07 Mo')
        long_rows = build_employee_reports(date(2026, 1, 1), date(2026, 12, 13), today=date(2026, 12, 13))[0]['days']
        unit, buckets = chart_buckets(long_rows)
        self.assertEqual((unit, len(buckets)), ('month', 12))
        unit, buckets = chart_buckets(long_rows[-100:])
        self.assertEqual(unit, 'week')

    def test_pdf_and_excel_files(self):
        report = self.report()[0]
        pdf = to_pdf(report)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertGreaterEqual(pdf.count(b'/Type /Page\n') + pdf.count(b'/Type /Page '), 2)

        workbook = load_workbook(BytesIO(to_xlsx(report)))
        self.assertEqual(workbook.sheetnames, ['Summary', 'Day-wise', 'Alerts', 'How to read'])
        summary = workbook['Summary']
        info = {summary.cell(row=r, column=1).value: summary.cell(row=r, column=2).value for r in range(4, 10)}
        self.assertEqual(info['Alias name'], 'Asha R')
        self.assertEqual(info['Report duration'], '7 Dec 2026 – 13 Dec 2026')
        self.assertEqual(len(summary._charts), 2)
        day_sheet = workbook['Day-wise']
        self.assertEqual(day_sheet['C2'].value, 'Shift Completed')
        self.assertEqual(day_sheet['C2'].fill.fgColor.rgb, '00DCFCE7')
        self.assertEqual(day_sheet['C3'].fill.fgColor.rgb, '00FEE2E2')

    def test_report_with_no_data_still_renders(self):
        nobody = make_employee('E3', 'Meena Shah', self.shift)
        report = self.report(employee_ids=[nobody.id])[0]
        self.assertTrue(to_pdf(report).startswith(b'%PDF'))
        load_workbook(BytesIO(to_xlsx(report)))

    def test_zip_for_several_employees(self):
        ravi = make_employee('E2', 'Ravi Kumar', self.shift)
        make_day(ravi, date(2026, 12, 7))
        content, filename, mime = build_download(self.report(), 'pdf', {'start': '2026-12-07', 'end': '2026-12-13'})
        self.assertEqual((filename, mime), ('employee-shift-reports-2026-12-07-to-2026-12-13-pdf.zip', 'application/zip'))
        names = zipfile.ZipFile(BytesIO(content)).namelist()
        self.assertEqual(names, [
            'shift-report-Asha-Rao-E1-2026-12-07-to-2026-12-13.pdf',
            'shift-report-Ravi-Kumar-E2-2026-12-07-to-2026-12-13.pdf',
        ])


class RecordedDetailsTests(TestCase):
    def test_record_day_keeps_stretch_times(self):
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        make_employee('E1', 'Asha Rao', shift, serial='SER123')
        logs = [log_row(ist(9, 9, 0), '1'), log_row(ist(9, 12, 0), '0'), log_row(ist(9, 13, 0), '1'), log_row(ist(9, 20, 0), '0')]
        client = FakeClient([raw_device('dev-1', 'SER123', False)], {'dev-1': logs})
        record_day(date(2026, 12, 9), client, now=ist(10, 4))
        stored = ShiftActivityDay.objects.get().details
        self.assertEqual(stored['inactive_periods'], [
            {'start': '2026-12-09T12:00:00+05:30', 'end': '2026-12-09T13:00:00+05:30', 'minutes': 60.0, 'reason': 'offline'},
        ])
        self.assertEqual([p['part'] for p in stored['outside_periods']], ['before', 'after'])


class EmployeeReportApiTests(APITestCase):
    def setUp(self):
        user = User.objects.create_user(email='hr@example.com', password='password', full_name='HR', role='hr')
        self.client.force_authenticate(user)
        shift = Shift.objects.create(name='Day Shift', start_time_ist=time(10, 30), end_time_ist=time(19, 30))
        self.asha = make_employee('E1', 'Asha Rao', shift)
        self.ravi = make_employee('E2', 'Ravi Kumar', shift)
        make_day(self.asha, date(2026, 12, 8))
        make_day(self.ravi, date(2026, 12, 8))
        self.url = reverse('shift-activity-employee-report')

    def test_one_employee_pdf(self):
        response = self.client.get(self.url, {
            'period': 'day', 'date': '2026-12-08', 'employee': self.asha.id, 'file': 'pdf',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('shift-report-Asha-Rao-E1-2026-12-08.pdf', response['Content-Disposition'])

    def test_one_employee_excel(self):
        response = self.client.get(self.url, {'period': 'week', 'date': '2026-12-08', 'employee': self.ravi.id, 'file': 'xlsx'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('Ravi-Kumar', response['Content-Disposition'])
        load_workbook(BytesIO(response.content))

    def test_everyone_as_zip(self):
        response = self.client.get(self.url, {'period': 'month', 'date': '2026-12-01', 'file': 'pdf'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/zip')
        self.assertEqual(len(zipfile.ZipFile(BytesIO(response.content)).namelist()), 2)

    def test_json_for_viewer_has_chart(self):
        response = self.client.get(self.url, {'period': 'week', 'date': '2026-12-08', 'employee': self.asha.id, 'file': 'json'})
        self.assertEqual(response.status_code, 200)
        report = response.data['results'][0]
        self.assertEqual(report['employee']['full_name'], 'Asha Rao')
        self.assertEqual(report['chart']['unit'], 'day')
        self.assertEqual(len(report['chart']['buckets']), len(report['days']))

    def test_no_core_process_filter(self):
        ShiftActivityDay.objects.filter(employee=self.ravi).update(core_process_code='', core_process_name='')
        ShiftActivityDay.objects.filter(employee=self.asha).update(core_process_code='FIN', core_process_name='Finance')
        response = self.client.get(reverse('shift-activity-generate-report'), {
            'group_by': 'employee', 'period': 'day', 'date': '2026-12-08', 'core_process': '__none__',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual([g['label'] for g in response.data['groups']], ['Ravi Kumar'])

    def test_nothing_matches(self):
        response = self.client.get(self.url, {'period': 'month', 'date': '2026-10-01', 'file': 'pdf'})
        self.assertEqual(response.status_code, 404)

    def test_bad_file_type(self):
        self.assertEqual(self.client.get(self.url, {'file': 'docx'}).status_code, 400)

    def test_employee_role_refused(self):
        viewer = User.objects.create_user(email='e@example.com', password='password', full_name='E', role='employee')
        self.client.force_authenticate(viewer)
        self.assertEqual(self.client.get(self.url).status_code, 403)
