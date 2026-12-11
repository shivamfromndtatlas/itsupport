"""Shift inactivity alerts and the shift activity report (SureMDM)."""
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ViewSet

from apps.users.permissions import IsITOrHROrSuperAdmin

from . import shift_activity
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
            'inactive_since',
            'detected_at',
            'resolved_at',
            'resolution',
            'acknowledged_at',
            'acknowledged_by_name',
        ]
        read_only_fields = fields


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
                'generated_at': timezone.now().isoformat(),
                'results': rows,
            }
        )
