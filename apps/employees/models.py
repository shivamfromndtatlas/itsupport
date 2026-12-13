from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver

from .base_org_assignment import should_assign_base_org

# What the portal shows (and accepts) for an employee who has no employee ID yet.
EMPLOYEE_ID_NOT_APPLICABLE = 'NA'
_NOT_APPLICABLE_SPELLINGS = {'na', 'n/a', 'n.a', 'n.a.'}


def normalize_employee_id(value):
    """Trim an employee ID; return None when it says "not applicable" (NA, N/A...).

    "Not applicable" is stored as NULL so that any number of employees can be
    waiting for an ID while real IDs stay unique (MySQL allows repeated NULLs
    in a unique column).
    """
    if value is None:
        return None
    value = str(value).strip()
    if value.lower() in _NOT_APPLICABLE_SPELLINGS:
        return None
    return value


# Days of the week shift tracking applies to (Monday=0 ... Sunday=6).
WEEKDAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
DEFAULT_SHIFT_WEEKDAYS = [0, 1, 2, 3, 4]


def default_shift_weekdays():
    """Mon-Fri: weekends are not tracked unless chosen per employee."""
    return list(DEFAULT_SHIFT_WEEKDAYS)


class Employee(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
        ('on_leave', 'On Leave'),
    ]

    CORE_PROCESS_CHOICES = [
        ('01AOS', 'AEIS Operating Process'),
        ('02BDP', 'Business Development Process'),
        ('03HRP', 'Peoples Process'),
        ('04OPS', 'Operations Management Process'),
        ('05QCP', 'Quality Assurance & Compliance Process'),
        ('06TMP', 'Technology Management Process'),
        ('07FIN', 'Finance Process'),
        ('08TRD', 'Training & Development Process'),
        ('09ILP', 'Innovation Lab Process'),
    ]

    # NULL = not applicable yet (shown as "NA"); see normalize_employee_id().
    employee_id = models.CharField(max_length=50, unique=True, null=True, blank=True)
    full_name = models.CharField(max_length=200)
    alias_name = models.CharField(max_length=100, blank=True)
    client_email = models.EmailField(null=True, blank=True, unique=True)
    official_email = models.EmailField(unique=True)
    contact_number = models.CharField(max_length=20, blank=True)
    core_process_code = models.CharField(max_length=10, choices=CORE_PROCESS_CHOICES, blank=True)
    core_process_name = models.CharField(max_length=200, blank=True)
    designation = models.CharField(max_length=200, blank=True)
    line_manager = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='subordinates'
    )
    organisations = models.ManyToManyField(
        'organisations.Organisation', blank=True, related_name='members'
    )
    shift = models.ForeignKey(
        'organisations.Shift', null=True, blank=True, on_delete=models.SET_NULL, related_name='employees'
    )
    # Weekdays (Monday=0) on which the shift applies; a shift occurrence is
    # tracked when the IST day it starts on is in this list.
    shift_weekdays = models.JSONField(default=default_shift_weekdays, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    date_of_joining = models.DateField(null=True, blank=True)
    date_of_separation = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'employees'
        ordering = ['full_name']

    @property
    def display_employee_id(self):
        return self.employee_id or EMPLOYEE_ID_NOT_APPLICABLE

    def __str__(self):
        return f'{self.full_name} ({self.display_employee_id})'


@receiver(post_save, sender=Employee)
def ensure_base_organisation_membership(sender, instance, created, **kwargs):
    if not should_assign_base_org():
        return

    if instance.organisations.count() == 0:
        from apps.organisations.models import Organisation

        base_org = Organisation.objects.filter(is_base=True).first()
        if base_org:
            instance.organisations.add(base_org)
