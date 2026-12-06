from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.employees import alias_rules
from apps.employees.models import Employee, normalize_employee_id
from apps.employees.serializers import CORE_PROCESS_MAP
from apps.users.permissions import IsHROrSuperAdmin, IsITOrHROrSuperAdmin

from .models import NewJoinerRequest
from .serializers import NewJoinerRequestSerializer


class NewJoinerRequestViewSet(viewsets.ModelViewSet):
    """
    HR creates new joiner requests.
    IT Specialists and Super Admins can confirm or reject them.
    On confirmation, an Employee record is automatically created.
    """

    queryset = NewJoinerRequest.objects.select_related(
        'submitted_by', 'confirmed_by'
    ).all()
    serializer_class = NewJoinerRequestSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        status_filter = self.request.query_params.get('status')

        if status_filter:
            valid_statuses = {choice[0] for choice in NewJoinerRequest.STATUS_CHOICES}
            if status_filter in valid_statuses:
                queryset = queryset.filter(status=status_filter)
            else:
                queryset = queryset.none()

        return queryset

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy'):
            return [IsHROrSuperAdmin()]
        # Requests carry joiners' personal email, phone and address.
        return [IsITOrHROrSuperAdmin()]

    def _ensure_pending(self, instance, verb):
        if instance.status != 'pending':
            raise ValidationError(
                {'detail': f'Only pending requests can be {verb}; this one is {instance.status}.'}
            )

    def perform_update(self, serializer):
        self._ensure_pending(serializer.instance, 'edited')
        serializer.save()

    def perform_destroy(self, instance):
        self._ensure_pending(instance, 'deleted')
        instance.delete()

    def perform_create(self, serializer):
        serializer.save(submitted_by=self.request.user)

    @action(detail=True, methods=['post'], url_path='confirm')
    def confirm(self, request, pk=None):
        """
        Mark the request as confirmed and auto-create the Employee record.
        """
        onboarding_request = self.get_object()

        try:
            with transaction.atomic():
                # Lock the request so two confirms can't both create an employee.
                onboarding_request = NewJoinerRequest.objects.select_for_update().get(
                    pk=onboarding_request.pk
                )
                if onboarding_request.status != 'pending':
                    return Response(
                        {'detail': f'Request is already {onboarding_request.status}.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                error = self._confirm_blocker(onboarding_request)
                if error:
                    return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)

                client_email = None
                if (onboarding_request.alias_name or '').strip():
                    try:
                        client_email = alias_rules.check_alias(
                            onboarding_request.full_name, onboarding_request.alias_name
                        )
                    except alias_rules.AliasError as exc:
                        return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                    if Employee.objects.filter(client_email__iexact=client_email).exists():
                        return Response(
                            {'detail': f'The client email {client_email} is already in use.'},
                            status=status.HTTP_400_BAD_REQUEST,
                        )

                # Create the employee first: if it fails, the request stays pending.
                employee = Employee.objects.create(
                    employee_id=normalize_employee_id(onboarding_request.employee_id),
                    full_name=onboarding_request.full_name,
                    alias_name=onboarding_request.alias_name,
                    client_email=client_email,
                    official_email=onboarding_request.personal_email,
                    contact_number=onboarding_request.contact_number,
                    core_process_code=onboarding_request.core_process,
                    core_process_name=CORE_PROCESS_MAP.get(onboarding_request.core_process, ''),
                    designation=onboarding_request.designation,
                    date_of_joining=onboarding_request.date_of_joining,
                )

                onboarding_request.status = 'confirmed'
                onboarding_request.confirmed_by = request.user
                onboarding_request.confirmed_at = timezone.now()
                onboarding_request.save()
        except IntegrityError:
            return Response(
                {'detail': 'An employee with this employee ID or email already exists.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                'detail': 'Request confirmed and employee record created.',
                'employee_id': employee.display_employee_id,
                'onboarding': NewJoinerRequestSerializer(onboarding_request).data,
            },
            status=status.HTTP_200_OK,
        )

    @staticmethod
    def _confirm_blocker(onboarding_request):
        """Why this request can't become an employee, or None if it can."""
        employee_id = normalize_employee_id(onboarding_request.employee_id)
        if employee_id and Employee.objects.filter(employee_id__iexact=employee_id).exists():
            return 'An employee with this employee ID already exists.'
        if Employee.objects.filter(official_email__iexact=onboarding_request.personal_email).exists():
            return 'An employee with this email already exists.'
        core_process = onboarding_request.core_process or ''
        if core_process and core_process not in CORE_PROCESS_MAP:
            return (
                f'Unknown core process "{core_process}". Edit the request and choose one of: '
                f'{", ".join(CORE_PROCESS_MAP)}.'
            )
        return None

    @action(detail=True, methods=['post'], url_path='reject')
    def reject(self, request, pk=None):
        """Mark the request as rejected."""
        onboarding_request = self.get_object()

        if onboarding_request.status != 'pending':
            return Response(
                {'detail': f'Request is already {onboarding_request.status}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        onboarding_request.status = 'rejected'
        onboarding_request.confirmed_by = request.user
        onboarding_request.confirmed_at = timezone.now()
        onboarding_request.save()

        return Response(
            {
                'detail': 'Request rejected.',
                'onboarding': NewJoinerRequestSerializer(onboarding_request).data,
            },
            status=status.HTTP_200_OK,
        )
