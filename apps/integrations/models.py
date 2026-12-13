from django.conf import settings
from django.db import models

from .fields import EncryptedTextField


# Credential fields (secrets, API keys, tokens, service-account keys) use
# EncryptedTextField: encrypted at rest with settings.FIELD_ENCRYPTION_KEY.


class TrellixConnection(models.Model):
    base_url = models.URLField(default='https://api.manage.trellix.com')
    auth_url = models.URLField(default='https://iam.cloud.trellix.com/iam/v1.0/token')
    tenant_name = models.CharField(max_length=200, blank=True)
    tenant_id = models.CharField(max_length=100, blank=True)
    client_id = models.CharField(max_length=200, blank=True)
    client_secret = EncryptedTextField(blank=True)
    api_key = EncryptedTextField(blank=True)
    scope = models.CharField(max_length=500, blank=True, default='epo.device.r epo.evt.r')
    is_active = models.BooleanField(default=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True)
    last_test_message = models.TextField(blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    # Enrolled devices as last read from Trellix, for licence seat usage
    # (see apps/inventory/device_seats.py).
    device_snapshot = models.JSONField(default=list, blank=True, editable=False)
    device_snapshot_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'trellix_connections'

    def __str__(self):
        return f'Trellix ({self.tenant_name or self.base_url})'


class SynthesiaConnection(models.Model):
    name = models.CharField(max_length=200, blank=True, help_text='Label for this Synthesia workspace, e.g. ATLAS.')
    base_url = models.URLField(default='https://api.synthesia.io/v2')
    api_key = EncryptedTextField(blank=True)
    is_active = models.BooleanField(default=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True)
    last_test_message = models.TextField(blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    # Synthesia's API exposes no plan/subscription endpoint, so these are
    # entered and kept up to date by hand rather than synced.
    plan_name = models.CharField(max_length=200, blank=True)
    billing_period = models.CharField(
        max_length=10,
        choices=[('monthly', 'Monthly'), ('annual', 'Annual')],
        default='annual',
    )
    credit_allowance = models.PositiveIntegerField(null=True, blank=True)
    billing_cycle_renews_on = models.DateField(null=True, blank=True)
    # True credit-consumption data lives behind Synthesia's Audit Logs API,
    # which is an Enterprise-only feature (confirmed against this Creator-plan
    # key: the endpoint itself responds, but there's no API route on this tier
    # to look up the workspaceId it requires). As a self-updating stand-in,
    # `sync_synthesia_credits` recomputes an estimate on a schedule from video
    # durations (2 credits/sec) for everything created in the current billing
    # cycle. It's a floor: dubbing, re-renders and personalization all draw
    # from the same credit pool but never show up in the videos list.
    credits_used_estimated = models.PositiveIntegerField(null=True, blank=True)
    credits_used_synced_at = models.DateTimeField(null=True, blank=True)
    # Optional manual correction. When set, it wins over the auto estimate
    # above; copied by hand from the "Usage" panel on the Synthesia dashboard
    # when a pinpoint figure is needed. Clear it to fall back to the estimate.
    credits_used_override = models.PositiveIntegerField(null=True, blank=True)
    credits_used_override_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'synthesia_connections'

    def __str__(self):
        return f'Synthesia ({self.name or self.base_url})'


class SynthesiaInvoice(models.Model):
    # There's no Synthesia billing/invoice API either, so these are logged
    # by hand from the invoice emails Synthesia sends.
    connection = models.ForeignKey(SynthesiaConnection, on_delete=models.CASCADE, related_name='invoices')
    payment_date = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default='USD')
    invoice_number = models.CharField(max_length=100, blank=True)
    invoice_file = models.FileField(upload_to='synthesia_invoices/')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'synthesia_invoices'
        ordering = ['-payment_date', '-created_at']

    def __str__(self):
        return f'{self.payment_date} - {self.amount} {self.currency}'


class TeamViewerConnection(models.Model):
    name = models.CharField(max_length=200, blank=True, help_text='Label for this TeamViewer token, e.g. which account it belongs to.')
    base_url = models.URLField(default='https://webapi.teamviewer.com/api/v1')
    api_token = EncryptedTextField(blank=True)
    is_active = models.BooleanField(default=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True)
    last_test_message = models.TextField(blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'teamviewer_connections'

    def __str__(self):
        return f'TeamViewer ({self.name or self.base_url})'


class DellSupportConnection(models.Model):
    """
    Credentials for the Dell TechDirect / Dell APIs OAuth2 client used to look up
    a Dell asset's warranty entitlements and original shipped configuration by
    service tag. Dell's public support pages block automated access, so this is
    the supported path. Register at techdirect.dell.com -> APIs.
    """

    base_url = models.URLField(
        default='https://apigtwb2c.us.dell.com',
        help_text='Dell API gateway. US: apigtwb2c.us.dell.com, EU: apigtwb2c.eu.dell.com',
    )
    client_id = models.CharField(max_length=200, blank=True)
    client_secret = EncryptedTextField(blank=True)
    is_active = models.BooleanField(default=True)
    # Cached OAuth2 bearer token (client_credentials grant, ~1h lifetime).
    access_token = EncryptedTextField(blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True)
    last_test_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'dell_support_connections'

    def __str__(self):
        return f'Dell TechDirect ({self.base_url})'


class GoogleWorkspaceConnection(models.Model):
    """
    One row per Google Workspace domain the portal reads the directory of.

    Access is a service account with domain-wide delegation: the account signs a
    JWT that names ``admin_email`` as the ``sub`` to impersonate, and Google
    hands back a short-lived read-only Admin SDK Directory token. Each domain
    gets its own row because two domains may belong to two separate Workspace
    accounts, and delegation is granted per account.
    """

    domain = models.CharField(max_length=253, unique=True, help_text='Primary or secondary domain, e.g. example.com.')
    label = models.CharField(max_length=200, blank=True)
    admin_email = models.EmailField(help_text='Super admin the service account impersonates.')
    service_account_json = EncryptedTextField(blank=True)
    # Denormalised from the key so the UI can show which client ID to
    # authorise in the Admin console (it asks for the numeric ID, not the
    # email) without ever exposing the private key.
    service_account_email = models.CharField(max_length=255, blank=True)
    service_account_client_id = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True)
    last_test_message = models.TextField(blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'google_workspace_connections'
        ordering = ['domain']

    def __str__(self):
        return f'Google Workspace ({self.domain})'


class DriveSharingScan(models.Model):
    """
    One pass over every connected domain's Drive: each user's owned files plus every shared
    drive. The shares it finds replace those of the previous completed scan.
    """

    STATUS_CHOICES = [('running', 'Running'), ('completed', 'Completed'), ('failed', 'Failed')]

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='running')
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    users_total = models.PositiveIntegerField(default=0)
    users_scanned = models.PositiveIntegerField(default=0)
    shared_drives_scanned = models.PositiveIntegerField(default=0)
    shares_found = models.PositiveIntegerField(default=0)
    # [{"target": "user@x.com" | "Shared drive: Finance", "error": "..."}], capped.
    errors = models.JSONField(default=list, blank=True)
    message = models.TextField(blank=True)

    class Meta:
        db_table = 'google_drive_sharing_scans'
        ordering = ['-started_at']


class DriveShare(models.Model):
    """One sharing entry (a permission) on a Drive item, as seen by a scan. The owner's own entry is never stored."""

    AUDIENCE_CHOICES = [('internal', 'Internal'), ('external', 'External'), ('anyone', 'Anyone with the link')]

    scan = models.ForeignKey(DriveSharingScan, on_delete=models.CASCADE, related_name='shares')
    connection = models.ForeignKey(GoogleWorkspaceConnection, on_delete=models.CASCADE, related_name='+')
    file_id = models.CharField(max_length=200)
    file_name = models.CharField(max_length=500, blank=True)
    mime_type = models.CharField(max_length=200, blank=True)
    web_view_link = models.URLField(max_length=1000, blank=True)
    modified_at = models.DateTimeField(null=True, blank=True)
    # My Drive items have an owner; shared drive items (and the drives themselves) don't.
    owner_email = models.CharField(max_length=254, blank=True)
    shared_drive_id = models.CharField(max_length=200, blank=True)
    shared_drive_name = models.CharField(max_length=500, blank=True)
    is_shared_drive_member = models.BooleanField(default=False, help_text='A member of the shared drive itself.')
    permission_id = models.CharField(max_length=200)
    permission_type = models.CharField(max_length=20)  # user, group, domain, anyone
    role = models.CharField(max_length=30)
    email = models.CharField(max_length=254, blank=True)
    domain = models.CharField(max_length=253, blank=True)
    display_name = models.CharField(max_length=300, blank=True)
    audience = models.CharField(max_length=20, choices=AUDIENCE_CHOICES)
    discoverable = models.BooleanField(default=False)
    inherited = models.BooleanField(default=False)
    inherited_from = models.CharField(max_length=200, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )

    class Meta:
        db_table = 'google_drive_shares'
        ordering = ['file_name', 'id']
        indexes = [
            models.Index(fields=['scan', 'audience']),
            models.Index(fields=['file_id']),
        ]


class DriveShareRevocation(models.Model):
    """Audit trail of every removal attempted from the portal, kept after the share rows are replaced."""

    connection = models.ForeignKey(GoogleWorkspaceConnection, null=True, on_delete=models.SET_NULL, related_name='+')
    file_id = models.CharField(max_length=200)
    file_name = models.CharField(max_length=500, blank=True)
    owner_email = models.CharField(max_length=254, blank=True)
    shared_drive_name = models.CharField(max_length=500, blank=True)
    permission_id = models.CharField(max_length=200)
    permission_type = models.CharField(max_length=20)
    role = models.CharField(max_length=30)
    shared_with = models.CharField(max_length=300, blank=True)
    audience = models.CharField(max_length=20)
    succeeded = models.BooleanField(default=False)
    message = models.TextField(blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    revoked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'google_drive_share_revocations'
        ordering = ['-revoked_at']


class SureMDMConnection(models.Model):
    base_url = models.URLField(default='https://suremdm.42gears.com/api')
    username = models.CharField(max_length=200, blank=True)
    password = EncryptedTextField(blank=True)
    api_key = EncryptedTextField(blank=True)
    is_active = models.BooleanField(default=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=20, blank=True)
    last_test_message = models.TextField(blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    # Enrolled devices as last read from SureMDM, for licence seat usage
    # (see apps/inventory/device_seats.py).
    device_snapshot = models.JSONField(default=list, blank=True, editable=False)
    device_snapshot_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'suremdm_connections'

    def __str__(self):
        return f'SureMDM ({self.base_url})'


class ShiftInactivityAlert(models.Model):
    """An employee was inactive during their shift.

    Inactive means the SureMDM device stayed offline (reason "offline"), or it
    was online but its keyboard and mouse went unused (reason "idle", reported
    by the idle reporter script), for the inactivity threshold (30 minutes by
    default) inside the employee's shift window. Resolved when the device comes
    back online or is used again, or the shift ends. At most one alert per
    employee is open at a time.
    """

    REASON_OFFLINE = 'offline'
    REASON_IDLE = 'idle'
    REASON_CHOICES = [
        (REASON_OFFLINE, 'Device offline'),
        (REASON_IDLE, 'No keyboard or mouse input'),
    ]

    RESOLVED_BACK_ONLINE = 'back_online'
    RESOLVED_ACTIVITY_RESUMED = 'activity_resumed'
    RESOLVED_SHIFT_ENDED = 'shift_ended'
    RESOLVED_NO_LONGER_TRACKED = 'no_longer_tracked'
    RESOLUTION_CHOICES = [
        (RESOLVED_BACK_ONLINE, 'Device back online'),
        (RESOLVED_ACTIVITY_RESUMED, 'Keyboard or mouse used again'),
        (RESOLVED_SHIFT_ENDED, 'Shift ended'),
        (RESOLVED_NO_LONGER_TRACKED, 'No longer tracked'),
    ]

    employee = models.ForeignKey(
        'employees.Employee', on_delete=models.CASCADE, related_name='inactivity_alerts'
    )
    # Snapshots, so history still reads correctly after a shift or device changes.
    shift_name = models.CharField(max_length=100)
    shift_start = models.DateTimeField()
    shift_end = models.DateTimeField()
    device_names = models.CharField(max_length=500, blank=True)
    reason = models.CharField(max_length=20, choices=REASON_CHOICES, default=REASON_OFFLINE)
    inactive_since = models.DateTimeField()
    detected_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=30, choices=RESOLUTION_CHOICES, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )

    class Meta:
        db_table = 'shift_inactivity_alerts'
        ordering = ['-inactive_since']
        indexes = [models.Index(fields=['resolved_at'])]

    def __str__(self):
        return f'{self.employee} inactive since {self.inactive_since:%Y-%m-%d %H:%M}'


class SureMDMWallpaper(models.Model):
    """A desktop wallpaper pushed to Windows devices through SureMDM.

    Saving one creates a SureMDM File Transfer job that copies the image to
    C:\ProgramData\CompanyWallpaper\ and then runs the wallpaper script
    (scripts/suremdm/Set-Wallpaper.ps1). The job is applied to devices with
    the regular SureMDM deploy endpoint.
    """

    STYLE_CHOICES = [
        ('Fill', 'Fill'),
        ('Fit', 'Fit'),
        ('Stretch', 'Stretch'),
        ('Center', 'Center'),
        ('Tile', 'Tile'),
        ('Span', 'Span'),
    ]

    name = models.CharField(max_length=150)
    image = models.ImageField(upload_to='wallpapers/')
    style = models.CharField(max_length=10, choices=STYLE_CHOICES, default='Fill')
    lock = models.BooleanField(default=False)
    device_file_name = models.CharField(max_length=100, blank=True)
    suremdm_job_id = models.CharField(max_length=100, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'suremdm_wallpapers'
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class DeviceIdleReport(models.Model):
    """One keyboard/mouse idle reading sent by a laptop's idle reporter script.

    The script (scripts/suremdm/Install-IdleReporter.ps1, deployed through
    SureMDM) runs in the signed-in user's session every few minutes and reports
    how long ago the last keyboard or mouse input was. Each reading proves the
    device had no input from ``last_input_at`` to ``reported_at``.
    Serial number and device name are stored lower-cased for matching against
    SureMDM devices.
    """

    serial_number = models.CharField(max_length=100, blank=True)
    device_name = models.CharField(max_length=100, blank=True)
    windows_user = models.CharField(max_length=150, blank=True)
    idle_seconds = models.PositiveIntegerField()
    reported_at = models.DateTimeField()
    last_input_at = models.DateTimeField()

    class Meta:
        db_table = 'device_idle_reports'
        ordering = ['reported_at']
        indexes = [
            models.Index(fields=['serial_number', 'reported_at']),
            models.Index(fields=['device_name', 'reported_at']),
            models.Index(fields=['reported_at']),
        ]

    def __str__(self):
        return f'{self.device_name or self.serial_number}: idle {self.idle_seconds}s at {self.reported_at:%Y-%m-%d %H:%M}'


class ShiftActivityDay(models.Model):
    """One employee's shift activity for one shift day (the IST date the shift starts).

    Recorded once the shift has ended (apps/integrations/shift_reports.py), so
    weekly to yearly reports do not need SureMDM device logs again. Employee
    details, core process and shift are snapshots taken when recorded.
    Minutes are within the shift window.
    """

    employee = models.ForeignKey(
        'employees.Employee', on_delete=models.CASCADE, related_name='shift_activity_days'
    )
    date = models.DateField()
    employee_code = models.CharField(max_length=50, blank=True)
    employee_name = models.CharField(max_length=200)
    core_process_code = models.CharField(max_length=10, blank=True)
    core_process_name = models.CharField(max_length=200, blank=True)
    shift_name = models.CharField(max_length=100)
    shift_start_ist = models.TimeField()
    shift_end_ist = models.TimeField()
    # completed / day_off / no_device / log_unavailable (see shift_activity_report)
    status = models.CharField(max_length=30)
    device_names = models.CharField(max_length=500, blank=True)
    tracked_minutes = models.FloatField(default=0)
    online_minutes = models.FloatField(default=0)
    offline_minutes = models.FloatField(default=0)
    idle_minutes = models.FloatField(default=0)
    active_minutes = models.FloatField(default=0)
    idle_tracking = models.BooleanField(default=False)
    # Stretches of inactivity at or over the threshold (30 minutes by default).
    inactive_periods = models.PositiveIntegerField(default=0)
    inactive_minutes = models.FloatField(default=0)
    longest_inactive_minutes = models.FloatField(default=0)
    # Outside the shift: the rest of the day's 24-hour frame (the shift plus
    # half the gap to the neighbouring shifts), or all of it on a non-shift day.
    # "Active" excludes idle time only on laptops with the idle reporter.
    outside_online_minutes = models.FloatField(default=0)
    outside_active_minutes = models.FloatField(default=0)
    outside_inactive_minutes = models.FloatField(default=0)
    outside_before_active_minutes = models.FloatField(default=0)
    outside_after_active_minutes = models.FloatField(default=0)
    worked_outside = models.BooleanField(default=False)
    # The day's stretches, for the per-employee report:
    # {'inactive_periods': [{start, end, minutes, reason}],   # in the shift, 30+ min
    #  'outside_periods': [{start, end, minutes, part}]}      # active outside it, 15+ min
    # Times are ISO strings in IST. Empty for days recorded before it existed.
    details = models.JSONField(default=dict, blank=True)
    recorded_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'shift_activity_days'
        ordering = ['date', 'employee_name']
        constraints = [
            models.UniqueConstraint(fields=['employee', 'date'], name='uniq_shift_activity_day'),
        ]
        indexes = [models.Index(fields=['date'])]

    def __str__(self):
        return f'{self.employee_name} {self.date}: {self.status}'
