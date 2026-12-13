from rest_framework import serializers

from apps.organisations.models import Organisation, Shift
from apps.inventory.serializers import AssetSerializer, SoftwareLicenseSerializer
from apps.allocation.models import AssetAllocation, LicenseAllocation
from . import alias_rules
from .models import EMPLOYEE_ID_NOT_APPLICABLE, Employee, normalize_employee_id

CORE_PROCESS_MAP = dict(Employee.CORE_PROCESS_CHOICES)


class EmployeeIdField(serializers.CharField):
    """Employee ID that accepts "NA" (not applicable yet), stored as NULL, shown as "NA"."""

    def __init__(self, **kwargs):
        kwargs.setdefault('max_length', 50)
        super().__init__(**kwargs)

    def run_validation(self, data=serializers.empty):
        # Normalise after the length/blank checks, which can't handle None.
        return normalize_employee_id(super().run_validation(data))

    def to_representation(self, value):
        return value or EMPLOYEE_ID_NOT_APPLICABLE


class EmployeeIdDisplayMixin:
    """DRF skips a field's to_representation for None, so fill in "NA" here."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if 'employee_id' in data and not data['employee_id']:
            data['employee_id'] = EMPLOYEE_ID_NOT_APPLICABLE
        return data


class LineManagerSerializer(EmployeeIdDisplayMixin, serializers.ModelSerializer):
    """Minimal representation of a line manager (name + id)."""
    employee_id = EmployeeIdField(read_only=True)

    class Meta:
        model = Employee
        fields = ['id', 'employee_id', 'full_name']


class OrganisationReferenceSerializer(serializers.ModelSerializer):
    logo = serializers.ImageField(read_only=True)

    class Meta:
        model = Organisation
        fields = ['id', 'name', 'logo', 'is_base']


class ShiftReferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shift
        fields = ['id', 'name', 'start_time_ist', 'end_time_ist']


class EmployeeAssetAllocationSerializer(serializers.ModelSerializer):
    asset_detail = AssetSerializer(source='asset', read_only=True)
    assigned_by_name = serializers.CharField(source='assigned_by.full_name', read_only=True)
    recovered_by_name = serializers.CharField(source='recovered_by.full_name', read_only=True)

    class Meta:
        model = AssetAllocation
        fields = [
            'id',
            'asset',
            'asset_detail',
            'assigned_date',
            'recovered_date',
            'status',
            'notes',
            'assigned_by',
            'assigned_by_name',
            'recovered_by',
            'recovered_by_name',
            'created_at',
        ]
        read_only_fields = [
            'id',
            'asset',
            'asset_detail',
            'assigned_date',
            'recovered_date',
            'status',
            'notes',
            'assigned_by',
            'assigned_by_name',
            'recovered_by',
            'recovered_by_name',
            'created_at',
        ]


class EmployeeLicenseAllocationSerializer(serializers.ModelSerializer):
    license_detail = SoftwareLicenseSerializer(source='license', read_only=True)
    assigned_by_name = serializers.CharField(source='assigned_by.full_name', read_only=True)
    revoked_by_name = serializers.CharField(source='revoked_by.full_name', read_only=True)

    class Meta:
        model = LicenseAllocation
        fields = [
            'id',
            'license',
            'license_detail',
            'assigned_date',
            'revoked_date',
            'status',
            'notes',
            'assigned_by',
            'assigned_by_name',
            'revoked_by',
            'revoked_by_name',
            'created_at',
        ]
        read_only_fields = fields


class EmployeeSerializer(EmployeeIdDisplayMixin, serializers.ModelSerializer):
    line_manager_detail = LineManagerSerializer(source='line_manager', read_only=True)
    core_process_name = serializers.CharField(read_only=True)
    organisations = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Organisation.objects.all(), required=False
    )
    organisation_details = OrganisationReferenceSerializer(source='organisations', many=True, read_only=True)
    shift = serializers.PrimaryKeyRelatedField(
        queryset=Shift.objects.all(), required=False, allow_null=True
    )
    shift_detail = ShiftReferenceSerializer(source='shift', read_only=True)
    # Days of the week the shift is tracked on, Monday=0 ... Sunday=6.
    shift_weekdays = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=6), required=False
    )
    # Declared explicitly so "NA" is accepted for any number of employees; real
    # IDs are still checked for uniqueness in validate_employee_id().
    employee_id = EmployeeIdField()

    class Meta:
        model = Employee
        fields = [
            'id',
            'employee_id',
            'full_name',
            'alias_name',
            'client_email',
            'official_email',
            'contact_number',
            'core_process_code',
            'core_process_name',
            'designation',
            'line_manager',
            'line_manager_detail',
            'organisations',
            'organisation_details',
            'shift',
            'shift_detail',
            'shift_weekdays',
            'status',
            'date_of_joining',
            'date_of_separation',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'client_email', 'core_process_name', 'created_at', 'updated_at']
        extra_kwargs = {
            'official_email': {'validators': []},
            'contact_number': {'required': False, 'allow_blank': True},
            'line_manager': {'write_only': True, 'required': False, 'allow_null': True},
        }

    def _set_core_process_name(self, validated_data):
        code = validated_data.get('core_process_code', '')
        validated_data['core_process_name'] = CORE_PROCESS_MAP.get(code, '')
        return validated_data

    def validate_employee_id(self, value):
        if value is None:  # NA: no ID yet
            return None
        queryset = Employee.objects.filter(employee_id__iexact=value)
        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError('An employee with this employee ID already exists.')
        return value

    def validate_shift_weekdays(self, value):
        return sorted(set(value))

    def validate_official_email(self, value):
        queryset = Employee.objects.filter(official_email__iexact=value)
        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError('An employee with this email already exists.')
        return value

    def validate(self, attrs):
        alias_name = attrs.get('alias_name', self.instance.alias_name if self.instance else '')
        # An alias left untouched on an update doesn't need to be re-checked --
        # plenty of existing employees have an alias that was typed in (or
        # picked) before the initials-matching rule existed, and re-running
        # the check on every unrelated edit would block saving their record
        # forever. Only a newly-created or newly-changed alias gets checked.
        alias_changed = not self.instance or alias_name != self.instance.alias_name
        if (alias_name or '').strip() and alias_changed:
            full_name = attrs.get('full_name', self.instance.full_name if self.instance else '')
            try:
                attrs['client_email'] = alias_rules.check_alias(
                    full_name,
                    alias_name,
                    exclude_employee_id=self.instance.pk if self.instance else None,
                )
            except alias_rules.AliasError as exc:
                raise serializers.ValidationError({'alias_name': str(exc)})
        elif not (alias_name or '').strip() and 'alias_name' in attrs:
            attrs['client_email'] = None
        return attrs

    def create(self, validated_data):
        return super().create(self._set_core_process_name(validated_data))

    def update(self, instance, validated_data):
        if 'core_process_code' in validated_data:
            self._set_core_process_name(validated_data)
        return super().update(instance, validated_data)
