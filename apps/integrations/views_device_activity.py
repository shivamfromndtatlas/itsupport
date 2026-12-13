"""Endpoint the laptop idle reporter posts keyboard/mouse idle time to.

Laptops are not portal users, so this is authenticated with a shared token
(settings.DEVICE_ACTIVITY_TOKEN) sent in the X-Device-Token header. The token
can only add idle readings; it gives no read access to anything.
"""
import hmac
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import DeviceIdleReport

# A week: anything longer is a clock or script problem, not a reading.
MAX_IDLE_SECONDS = 7 * 24 * 3600


class DeviceIdleReportSerializer(serializers.Serializer):
    serial_number = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    device_name = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    windows_user = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    idle_seconds = serializers.IntegerField(min_value=0, max_value=MAX_IDLE_SECONDS)

    def validate(self, attrs):
        attrs['serial_number'] = attrs['serial_number'].strip().lower()
        attrs['device_name'] = attrs['device_name'].strip().lower()
        if not attrs['serial_number'] and not attrs['device_name']:
            raise serializers.ValidationError('Send serial_number or device_name.')
        return attrs


class DeviceActivityReportView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    def post(self, request):
        expected = getattr(settings, 'DEVICE_ACTIVITY_TOKEN', '')
        if not expected:
            return Response({'detail': 'Idle tracking is not set up on the portal.'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        sent = request.headers.get('X-Device-Token', '')
        if not hmac.compare_digest(sent.encode(), expected.encode()):
            return Response({'detail': 'Invalid device token.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = DeviceIdleReportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        now = timezone.now()
        data = serializer.validated_data
        DeviceIdleReport.objects.create(
            serial_number=data['serial_number'],
            device_name=data['device_name'],
            windows_user=data['windows_user'],
            idle_seconds=data['idle_seconds'],
            reported_at=now,
            last_input_at=now - timedelta(seconds=data['idle_seconds']),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
