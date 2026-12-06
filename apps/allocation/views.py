import io

import qrcode
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.inventory.models import Asset, SoftwareLicense
from apps.users.permissions import IsITOrHROrSuperAdmin, IsITSpecialistOrSuperAdmin

from .models import AssetAllocation, LicenseAllocation
from .serializers import AssetAllocationSerializer, LicenseAllocationSerializer


BLOCKED_ASSET_STATUSES = {
    'retired': 'This asset is retired and cannot be allocated.',
    'maintenance': 'This asset is under repair; recover it to stock before allocating it.',
}


def full_clean_or_400(instance):
    """Model validation errors as a DRF 400 instead of an unhandled 500."""
    try:
        instance.full_clean()
    except DjangoValidationError as exc:
        raise ValidationError(exc.message_dict if hasattr(exc, 'error_dict') else exc.messages)


def lock_asset_for_allocation(asset_id):
    """Lock the asset row and make sure nobody else holds it.

    Must run inside transaction.atomic(): the row lock serialises concurrent
    allocations of the same asset (MySQL has no partial unique constraint to
    enforce "one active allocation per asset" in the schema).
    """
    asset = Asset.objects.select_for_update().get(pk=asset_id)
    message = BLOCKED_ASSET_STATUSES.get(asset.status)
    if message:
        raise ValidationError({'asset': message})
    holder = (
        AssetAllocation.objects.filter(asset=asset, status='active')
        .select_related('employee')
        .first()
    )
    if holder:
        raise ValidationError({
            'asset': f'This asset is already allocated to {holder.employee.full_name}. Recover it first.',
        })
    return asset


def generate_qr_code(allocation):
    """Generate a QR code PNG for an AssetAllocation and attach it to the instance."""
    qr_data = (
        f"ASSET:{allocation.asset.asset_id}"
        f"|EMP:{allocation.employee.display_employee_id}"
        f"|DATE:{allocation.assigned_date}"
        f"|UUID:{allocation.qr_uuid}"
    )
    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(qr_data)
    qr.make(fit=True)
    img = qr.make_image(fill='black', back_color='white')
    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    filename = f'qr_{allocation.qr_uuid}.png'
    allocation.qr_code.save(filename, ContentFile(buffer.getvalue()), save=False)


class AssetAllocationViewSet(viewsets.ModelViewSet):
    """
    CRUD for asset allocations.
    On create: generates QR code image and sets Asset status to 'assigned'.
    recover action: marks allocation recovered, resets Asset status to 'available'.
    Write: IT specialist or super_admin. Read: all authenticated.
    """

    queryset = AssetAllocation.objects.select_related(
        'asset__asset_type',
        'employee',
        'assigned_by',
        'recovered_by',
    ).all()
    serializer_class = AssetAllocationSerializer

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy', 'recover'):
            return [IsITSpecialistOrSuperAdmin()]
        return [IsITOrHROrSuperAdmin()]

    def perform_create(self, serializer):
        with transaction.atomic():
            asset = lock_asset_for_allocation(serializer.validated_data['asset'].pk)
            allocation = AssetAllocation(**{**serializer.validated_data, 'asset': asset})
            allocation.assigned_by = self.request.user
            allocation.status = 'active'
            full_clean_or_400(allocation)
            allocation.save()
            # Generate QR code
            generate_qr_code(allocation)
            allocation.save()
            asset.set_status('assigned')
            asset.save(update_fields=['status', 'attribute_values'])
        serializer.instance = allocation

    def perform_update(self, serializer):
        new_asset = serializer.validated_data.get('asset')
        if new_asset is not None and new_asset.pk != serializer.instance.asset_id:
            raise ValidationError({
                'asset': 'The asset of an allocation cannot be changed. Recover it and create a new allocation.',
            })
        with transaction.atomic():
            allocation = serializer.save()
            full_clean_or_400(allocation)

    def perform_destroy(self, instance):
        with transaction.atomic():
            was_active = instance.status == 'active'
            asset_id = instance.asset_id
            instance.delete()
            if was_active:
                # Deleting a live allocation hands the asset back to stock.
                asset = Asset.objects.select_for_update().get(pk=asset_id)
                if not AssetAllocation.objects.filter(asset=asset, status='active').exists():
                    asset.set_status('available')
                    asset.save(update_fields=['status', 'attribute_values'])

    @action(detail=True, methods=['post'], url_path='recover')
    def recover(self, request, pk=None):
        """
        Mark the allocation as recovered and return the asset based on its condition.
        """
        allocation = self.get_object()

        condition_value = str(request.data.get('condition') or '').strip() or 'Good'
        condition_normalized = condition_value.lower()
        is_ok_condition = condition_normalized in {'good', 'ok', 'okay', 'fair'}
        availability_value = 'In Stock' if is_ok_condition else 'Under Repair'
        asset_status = 'available' if is_ok_condition else 'maintenance'

        with transaction.atomic():
            # Lock the row so two simultaneous recovers can't both run.
            allocation = AssetAllocation.objects.select_for_update().get(pk=allocation.pk)
            if allocation.status == 'recovered':
                return Response(
                    {'detail': 'Allocation is already recovered.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            allocation.status = 'recovered'
            allocation.recovered_by = request.user
            allocation.recovered_date = timezone.now().date()
            allocation.save(update_fields=['status', 'recovered_by', 'recovered_date'])

            asset = Asset.objects.select_for_update().get(pk=allocation.asset_id)
            attribute_values = dict(asset.attribute_values or {})
            condition_label = 'Good' if condition_normalized in {'good', 'ok', 'okay'} else 'Fair' if condition_normalized == 'fair' else condition_value
            attribute_values['condition'] = condition_label
            attribute_values['10'] = availability_value
            attribute_values['Availability Status'] = availability_value

            # Return asset to the right pool based on condition
            asset.attribute_values = attribute_values
            asset.set_status(asset_status, availability=availability_value)
            asset.save(update_fields=['status', 'attribute_values'])

        return Response(
            {
                'detail': 'Asset recovered successfully.',
                'allocation': AssetAllocationSerializer(
                    allocation, context={'request': request}
                ).data,
            },
            status=status.HTTP_200_OK,
        )

class LicenseAllocationViewSet(viewsets.ModelViewSet):
    """
    CRUD for software licence allocations.
    On create: decrements SoftwareLicense.available_seats.
    revoke action: increments available_seats back.
    Write: IT specialist or super_admin. Read: all authenticated.
    """

    queryset = LicenseAllocation.objects.select_related(
        'license',
        'employee',
        'asset',
        'asset__asset_type',
        'assigned_by',
        'revoked_by',
    ).all()
    serializer_class = LicenseAllocationSerializer

    def get_permissions(self):
        if self.action in (
            'create',
            'update',
            'partial_update',
            'destroy',
            'revoke',
            'assign_devices',
        ):
            return [IsITSpecialistOrSuperAdmin()]
        return [IsITOrHROrSuperAdmin()]

    def perform_create(self, serializer):
        data = serializer.validated_data
        with transaction.atomic():
            # Lock the licence row: seat checks and the decrement must not interleave.
            license_obj = SoftwareLicense.objects.select_for_update().get(pk=data['license'].pk)
            if not license_obj.is_unlimited and license_obj.available_seats <= 0:
                raise ValidationError('No available seats for this licence.')
            target = {'employee': data['employee']} if data.get('employee') else {'asset': data.get('asset')}
            if LicenseAllocation.objects.filter(license=license_obj, status='active', **target).exists():
                raise ValidationError('This licence is already allocated to that target.')
            allocation = LicenseAllocation(**{**data, 'license': license_obj})
            allocation.assigned_by = self.request.user
            allocation.status = 'active'
            full_clean_or_400(allocation)
            allocation.save()
            if not license_obj.is_unlimited:
                license_obj.available_seats -= 1
                license_obj.save(update_fields=['available_seats'])
        serializer.instance = allocation

    def perform_update(self, serializer):
        new_license = serializer.validated_data.get('license')
        if new_license is not None and new_license.pk != serializer.instance.license_id:
            raise ValidationError({
                'license': 'The licence of an allocation cannot be changed. Revoke it and create a new allocation.',
            })
        with transaction.atomic():
            allocation = serializer.save()
            full_clean_or_400(allocation)

    def perform_destroy(self, instance):
        with transaction.atomic():
            license_obj = SoftwareLicense.objects.select_for_update().get(pk=instance.license_id)
            was_active = instance.status == 'active'
            instance.delete()
            if was_active and not license_obj.is_unlimited:
                # Deleting a live allocation frees its seat.
                license_obj.available_seats = min(license_obj.available_seats + 1, license_obj.total_seats)
                license_obj.save(update_fields=['available_seats'])

    @action(detail=False, methods=['post'], url_path='assign-devices')
    def assign_devices(self, request):
        """
        Assign a single licence to one or more hardware assets (laptops/devices)
        in one call, without linking to any employee.
        Body: { license, asset_ids: [...], assigned_date, notes? }
        """
        license_id = request.data.get('license')
        asset_ids = request.data.get('asset_ids') or []
        assigned_date = request.data.get('assigned_date')
        notes = request.data.get('notes', '') or ''

        if not license_id:
            raise ValidationError({'license': 'This field is required.'})
        if not isinstance(asset_ids, (list, tuple)) or not asset_ids:
            raise ValidationError({'asset_ids': 'Select at least one asset.'})
        if not assigned_date:
            raise ValidationError({'assigned_date': 'This field is required.'})

        try:
            license_obj = SoftwareLicense.objects.get(pk=license_id)
        except (SoftwareLicense.DoesNotExist, ValueError, TypeError):
            raise ValidationError({'license': 'Invalid licence.'})

        wanted_ids = list(dict.fromkeys(str(a) for a in asset_ids))
        assets = list(Asset.objects.filter(pk__in=wanted_ids))
        found_ids = {str(a.pk) for a in assets}
        missing = [a for a in wanted_ids if a not in found_ids]
        if missing:
            raise ValidationError({'asset_ids': f'Unknown asset(s): {", ".join(missing)}.'})

        with transaction.atomic():
            # Lock the licence row for the whole check-then-assign sequence.
            license_obj = SoftwareLicense.objects.select_for_update().get(pk=license_obj.pk)
            created, skipped = self._assign_to_assets(request, license_obj, assets, assigned_date, notes)

        detail = f'Licence assigned to {len(created)} asset(s).'
        if skipped:
            detail += f' Skipped {len(skipped)} already assigned: {", ".join(skipped)}.'

        return Response(
            {
                'detail': detail,
                'created': LicenseAllocationSerializer(
                    created, many=True, context={'request': request}
                ).data,
                'skipped': skipped,
            },
            status=status.HTTP_201_CREATED,
        )

    def _assign_to_assets(self, request, license_obj, assets, assigned_date, notes):
        """Seat check and creation for assign_devices; caller holds the licence lock."""
        already_ids = set(
            LicenseAllocation.objects.filter(
                license=license_obj, asset__in=assets, status='active'
            ).values_list('asset_id', flat=True)
        )
        to_assign = [a for a in assets if a.pk not in already_ids]
        skipped = sorted(a.asset_id for a in assets if a.pk in already_ids)

        if not to_assign:
            raise ValidationError(
                {'asset_ids': 'All selected assets already have an active allocation for this licence.'}
            )

        required = len(to_assign)
        if not license_obj.is_unlimited and license_obj.available_seats < required:
            raise ValidationError(
                {
                    'asset_ids': (
                        f'Not enough seats for this licence: {license_obj.available_seats} available, '
                        f'{required} needed.'
                    )
                }
            )

        created = []
        for asset in to_assign:
            allocation = LicenseAllocation(
                license=license_obj,
                asset=asset,
                assigned_by=request.user,
                assigned_date=assigned_date,
                notes=notes,
                status='active',
            )
            full_clean_or_400(allocation)
            allocation.save()
            created.append(allocation)
        if not license_obj.is_unlimited:
            license_obj.available_seats -= required
            license_obj.save(update_fields=['available_seats'])
        return created, skipped

    @action(detail=True, methods=['post'], url_path='revoke')
    def revoke(self, request, pk=None):
        """
        Revoke the licence allocation and return the seat to the pool.
        """
        allocation = self.get_object()

        with transaction.atomic():
            allocation = LicenseAllocation.objects.select_for_update().get(pk=allocation.pk)
            if allocation.status == 'revoked':
                return Response(
                    {'detail': 'Allocation is already revoked.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            allocation.status = 'revoked'
            allocation.revoked_by = request.user
            allocation.revoked_date = timezone.now().date()
            allocation.save()

            # Return seat to licence pool (never beyond the licence total)
            license_obj = SoftwareLicense.objects.select_for_update().get(pk=allocation.license_id)
            if not license_obj.is_unlimited:
                license_obj.available_seats = min(license_obj.available_seats + 1, license_obj.total_seats)
                license_obj.save(update_fields=['available_seats'])

        return Response(
            {
                'detail': 'Licence allocation revoked successfully.',
                'allocation': LicenseAllocationSerializer(
                    allocation, context={'request': request}
                ).data,
            },
            status=status.HTTP_200_OK,
        )


@api_view(['GET'])
@permission_classes([IsITOrHROrSuperAdmin])
def scan_qr(request, qr_uuid):
    """
    GET /allocation/scan/<uuid>/
    QR code lookup for staff — returns allocation info. Requires an IT, HR or
    super admin login: the payload includes the employee's contact details.
    """
    try:
        allocation = AssetAllocation.objects.select_related(
            'asset__asset_type',
            'employee',
            'assigned_by',
        ).get(qr_uuid=qr_uuid)
    except AssetAllocation.DoesNotExist:
        return Response(
            {'detail': 'No allocation found for this QR code.'},
            status=status.HTTP_404_NOT_FOUND,
        )

    return Response(
        AssetAllocationSerializer(allocation, context={'request': request}).data,
        status=status.HTTP_200_OK,
    )
