"""Shift inactivity alerts and the shift activity report (SureMDM + idle reporter)."""
from django.conf import settings
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ViewSet

from apps.users.permissions import IsITOrHROrSuperAdmin

from . import employee_shift_report, employee_shift_report_export, shift_activity, shift_report_export, shift_reports
from .models import ShiftInactivityAlert
from .suremdm import SureMDMError


class ShiftInactivityAlertSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_code = serializers.CharField(source='employee.display_employee_id', read_only=True)
    acknowledged_by_name = serializers.CharField(source='acknowledged_by.full_name', read_only=True, default='')

    class Meta:
        model = ShiftInactivityAlert
        fields = [
            'id',
            'employee',
            'employee_name',
            'employee_code',
            'shift_name',
            'shift_start',
            'shift_end',
            'device_names',
            'reason',
            'inactive_since',
            'detected_at',
            'resolved_at',
            'resolution',
            'acknowledged_at',
            'acknowledged_by_name',
        ]
        read_only_fields = fields


NO_CORE_PROCESS = '__none__'


def _core_process_filter(params):
    """?core_process= values; '__none__' picks days recorded without a core process."""
    return ['' if value == NO_CORE_PROCESS else value for value in params.getlist('core_process') if value]


class ShiftActivityViewSet(ViewSet):
    permission_classes = [IsITOrHROrSuperAdmin]

    @action(detail=False, methods=['get'], url_path='alerts')
    def alerts(self, request):
        """Open alerts. Starts a background SureMDM check when the last one is stale."""
        configured = shift_activity.get_configured_client() is not None
        if configured:
            shift_activity.trigger_check_if_due()
        queryset = (
            ShiftInactivityAlert.objects.filter(resolved_at__isnull=True)
            .select_related('employee', 'acknowledged_by')
            .order_by('acknowledged_at', 'inactive_since')
        )
        last = shift_activity.last_check_time()
        return Response(
            {
                'configured': configured,
                'last_checked_at': last.isoformat() if last else None,
                'threshold_minutes': int(shift_activity.inactivity_threshold().total_seconds() // 60),
                'results': ShiftInactivityAlertSerializer(queryset, many=True).data,
            }
        )

    @action(detail=False, methods=['get'], url_path='alert-history')
    def alert_history(self, request):
        day = parse_date(request.query_params.get('date') or '') or timezone.localdate()
        queryset = (
            ShiftInactivityAlert.objects.filter(inactive_since__date=day)
            .select_related('employee', 'acknowledged_by')
        )
        return Response({'date': day.isoformat(), 'results': ShiftInactivityAlertSerializer(queryset, many=True).data})

    @action(detail=True, methods=['post'], url_path='acknowledge')
    def acknowledge(self, request, pk=None):
        alert = ShiftInactivityAlert.objects.filter(pk=pk).first()
        if alert is None:
            return Response({'detail': 'Alert not found.'}, status=status.HTTP_404_NOT_FOUND)
        if alert.acknowledged_at is None:
            alert.acknowledged_at = timezone.now()
            alert.acknowledged_by = request.user
            alert.save(update_fields=['acknowledged_at', 'acknowledged_by'])
        return Response(ShiftInactivityAlertSerializer(alert).data)

    @action(detail=False, methods=['post'], url_path='check')
    def check(self, request):
        """Run the inactivity check now and return its summary."""
        summary = shift_activity.run_inactivity_check()
        if summary['error']:
            return Response({'detail': summary['error']}, status=status.HTTP_400_BAD_REQUEST)
        summary['checked_at'] = summary['checked_at'].isoformat()
        return Response(summary)

    @action(detail=False, methods=['get'], url_path='report')
    def report(self, request):
        """Per-employee activity for the shift that starts on ?date= (IST, default today)."""
        day = parse_date(request.query_params.get('date') or '') or timezone.localdate()
        client = shift_activity.get_configured_client()
        if client is None:
            return Response({'detail': 'SureMDM is not configured.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rows = shift_activity.shift_activity_report(day, client)
        except SureMDMError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(
            {
                'date': day.isoformat(),
                'threshold_minutes': int(shift_activity.inactivity_threshold().total_seconds() // 60),
                'required_active_hours': shift_activity.required_active_minutes() / 60,
                'generated_at': timezone.now().isoformat(),
                # Laptops can post keyboard/mouse idle time (DEVICE_ACTIVITY_TOKEN is set).
                'idle_tracking_configured': bool(getattr(settings, 'DEVICE_ACTIVITY_TOKEN', '')),
                'results': rows,
            }
        )

    @action(detail=False, methods=['get'], url_path='report-options')
    def report_options(self, request):
        """Choices for the report generator: employees, core processes and shifts with records."""
        from apps.employees.models import Employee
        from apps.organisations.models import Shift

        from .models import ShiftActivityDay

        recorded = ShiftActivityDay.objects.values('employee_id', 'employee_name', 'employee_code').distinct()
        employees = {
            row['employee_id']: {'id': row['employee_id'], 'name': row['employee_name'], 'code': row['employee_code']}
            for row in recorded
        }
        for employee in Employee.objects.filter(shift__isnull=False):
            employees.setdefault(
                employee.id,
                {'id': employee.id, 'name': employee.full_name, 'code': employee.display_employee_id or ''},
            )
        shifts = set(Shift.objects.values_list('name', flat=True))
        shifts.update(ShiftActivityDay.objects.values_list('shift_name', flat=True).distinct())
        dates = ShiftActivityDay.objects.order_by('date').values_list('date', flat=True)
        return Response({
            'employees': sorted(employees.values(), key=lambda e: e['name'].lower()),
            'core_processes': [{'code': code, 'name': name} for code, name in Employee.CORE_PROCESS_CHOICES],
            'shifts': sorted(shifts, key=str.lower),
            'first_recorded_date': dates.first().isoformat() if dates.exists() else None,
            'last_recorded_date': dates.last().isoformat() if dates.exists() else None,
        })

    @action(detail=False, methods=['get'], url_path='generate-report')
    def generate_report(self, request):
        """Grouped shift activity over a period.

        ?group_by=employee|core_process|shift
        &period=day|week|month|quarter|year|custom
        &date=YYYY-MM-DD (any day in the period) or &start=&end= (custom)
        &employee=<id> &core_process=<code> &shift=<name> (each repeatable)
        &file=json|xlsx|pdf
        """
        from apps.employees.models import Employee

        params = request.query_params
        try:
            employee_ids = [int(value) for value in params.getlist('employee') if value]
        except ValueError:
            return Response({'detail': 'Invalid employee.'}, status=status.HTTP_400_BAD_REQUEST)
        core_processes = _core_process_filter(params)
        shift_names = [value for value in params.getlist('shift') if value]
        group_by = params.get('group_by') or 'employee'
        file_type = params.get('file') or 'json'
        if file_type not in ('json', 'xlsx', 'pdf'):
            return Response({'detail': 'file must be json, xlsx or pdf.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            start, end, label = shift_reports.resolve_period(
                params.get('period') or 'month',
                ref=parse_date(params.get('date') or ''),
                start=parse_date(params.get('start') or ''),
                end=parse_date(params.get('end') or ''),
            )
            report = shift_reports.build_report(
                group_by, start, end, period_type=params.get('period') or 'month', period_label=label,
                employee_ids=employee_ids, core_processes=core_processes, shift_names=shift_names,
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if file_type == 'json':
            report['day_count'] = len(report.pop('days'))
            report['alert_count'] = len(report.pop('alerts'))
            return Response(report)

        core_names = dict(Employee.CORE_PROCESS_CHOICES)
        filters = [
            ('Employees', list(Employee.objects.filter(id__in=employee_ids).order_by('full_name').values_list('full_name', flat=True))),
            ('Core processes', [core_names.get(code, code) for code in core_processes]),
            ('Shifts', shift_names),
        ]
        stem = f"shift-activity-by-{group_by.replace('_', '-')}-{start.isoformat()}-to-{end.isoformat()}"
        if file_type == 'xlsx':
            response = HttpResponse(shift_report_export.to_xlsx(report, filters), content_type=shift_report_export.XLSX_MIME_TYPE)
            filename = f'{stem}.xlsx'
        else:
            response = HttpResponse(shift_report_export.to_pdf(report, filters), content_type=shift_report_export.PDF_MIME_TYPE)
            filename = f'{stem}.pdf'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    @action(detail=False, methods=['get'], url_path='employee-report')
    def employee_report(self, request):
        """A separate, detailed day-by-day report per employee, as PDF or Excel.

        Same period and filter parameters as generate-report (employee, core_process,
        shift; with none, every employee with recorded days in the period).
        &file=pdf|xlsx|json. One employee downloads as a single file, several as a
        ZIP holding one file per employee.
        """
        params = request.query_params
        try:
            employee_ids = [int(value) for value in params.getlist('employee') if value]
        except ValueError:
            return Response({'detail': 'Invalid employee.'}, status=status.HTTP_400_BAD_REQUEST)
        file_type = params.get('file') or 'pdf'
        if file_type not in ('pdf', 'xlsx', 'json'):
            return Response({'detail': 'file must be pdf, xlsx or json.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            start, end, label = shift_reports.resolve_period(
                params.get('period') or 'month',
                ref=parse_date(params.get('date') or ''),
                start=parse_date(params.get('start') or ''),
                end=parse_date(params.get('end') or ''),
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        reports = employee_shift_report.build_employee_reports(
            start, end, period_label=label, employee_ids=employee_ids,
            core_processes=_core_process_filter(params),
            shift_names=[v for v in params.getlist('shift') if v],
        )
        if not reports:
            return Response(
                {'detail': 'No employees with recorded shift days match these filters in this period.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if file_type == 'json':
            # For the in-page viewer: the chart series the PDF draws, ready to plot.
            for report in reports:
                unit, buckets = employee_shift_report.chart_buckets(report['days'])
                report['chart'] = {
                    'unit': unit,
                    'buckets': [
                        {key: round(value, 2) if isinstance(value, float) else value for key, value in b.items()}
                        for b in buckets
                    ],
                }
            return Response({'count': len(reports), 'results': reports})
        content, filename, mime = employee_shift_report_export.build_download(
            reports, file_type, {'start': start.isoformat(), 'end': end.isoformat()},
        )
        response = HttpResponse(content, content_type=mime)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response
