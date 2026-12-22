from datetime import date

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.permissions import IsITSpecialistOrSuperAdmin

from .models import Asset
from .warranty import is_warranty_device, set_manual_warranty, start_background_sync, sync_status, warranty_rows


class WarrantyListView(APIView):
    """Every device in the register with its warranty plan and end date."""

    permission_classes = [IsITSpecialistOrSuperAdmin]

    def get(self, request):
        return Response({'rows': warranty_rows(), 'sync': sync_status()})


class WarrantySyncView(APIView):
    """Start a Dell / Lenovo lookup for every supported device (GET: progress)."""

    permission_classes = [IsITSpecialistOrSuperAdmin]

    def get(self, request):
        return Response(sync_status())

    def post(self, request):
        only_missing = str(request.data.get('only_missing', '')).lower() in ('1', 'true', 'yes')
        return Response(start_background_sync(only_missing=only_missing), status=status.HTTP_202_ACCEPTED)


class WarrantyManualView(APIView):
    """Set (or clear, with blank values) the hand-entered warranty plan / end date."""

    permission_classes = [IsITSpecialistOrSuperAdmin]

    def patch(self, request, asset_pk):
        asset = Asset.objects.select_related('asset_type').filter(pk=asset_pk).first()
        if asset is None or not is_warranty_device(asset):
            return Response({'detail': 'Device not found.'}, status=status.HTTP_404_NOT_FOUND)
        end_text = (request.data.get('manual_end_date') or '').strip()
        try:
            end_date = date.fromisoformat(end_text) if end_text else None
        except ValueError:
            return Response({'manual_end_date': 'Use the format YYYY-MM-DD.'}, status=status.HTTP_400_BAD_REQUEST)
        set_manual_warranty(asset, request.data.get('manual_plan', ''), end_date, request.user)
        row = next((item for item in warranty_rows() if item['id'] == asset.pk), None)
        return Response(row)
