from django.contrib import admin

from .models import (
    DellSupportConnection,
    GoogleWorkspaceConnection,
    SureMDMConnection,
    SynthesiaConnection,
    SynthesiaInvoice,
    TeamViewerConnection,
    TrellixConnection,
)


@admin.register(GoogleWorkspaceConnection)
class GoogleWorkspaceConnectionAdmin(admin.ModelAdmin):
    list_display = ('domain', 'admin_email', 'service_account_email', 'is_active', 'last_test_status', 'last_tested_at', 'last_synced_at')
    readonly_fields = (
        'created_at', 'updated_at', 'service_account_email', 'service_account_client_id',
        'last_tested_at', 'last_test_status', 'last_test_message', 'last_synced_at',
    )
    exclude = ('service_account_json',)


@admin.register(DellSupportConnection)
class DellSupportConnectionAdmin(admin.ModelAdmin):
    list_display = ('base_url', 'client_id', 'is_active', 'last_test_status', 'last_tested_at')
    readonly_fields = (
        'created_at', 'updated_at', 'token_expires_at',
        'last_tested_at', 'last_test_status', 'last_test_message',
    )
    # Credentials are managed from the portal's Integrations page, never shown here.
    exclude = ('client_secret', 'access_token')


@admin.register(SynthesiaConnection)
class SynthesiaConnectionAdmin(admin.ModelAdmin):
    list_display = ('name', 'base_url', 'plan_name', 'is_active', 'last_test_status', 'last_tested_at', 'last_synced_at')
    readonly_fields = ('created_at', 'updated_at', 'last_tested_at', 'last_test_status', 'last_test_message', 'last_synced_at')
    exclude = ('api_key',)


@admin.register(SynthesiaInvoice)
class SynthesiaInvoiceAdmin(admin.ModelAdmin):
    list_display = ('payment_date', 'amount', 'currency', 'invoice_number', 'connection')
    readonly_fields = ('created_at',)


@admin.register(SureMDMConnection)
class SureMDMConnectionAdmin(admin.ModelAdmin):
    list_display = ('base_url', 'username', 'is_active', 'last_test_status', 'last_tested_at', 'last_synced_at')
    readonly_fields = ('created_at', 'updated_at', 'last_tested_at', 'last_test_status', 'last_test_message', 'last_synced_at')
    exclude = ('password', 'api_key')


@admin.register(TrellixConnection)
class TrellixConnectionAdmin(admin.ModelAdmin):
    list_display = ('tenant_name', 'tenant_id', 'is_active', 'last_test_status', 'last_tested_at', 'last_synced_at')
    readonly_fields = ('created_at', 'updated_at', 'last_tested_at', 'last_test_status', 'last_test_message', 'last_synced_at')
    exclude = ('client_secret', 'api_key')


@admin.register(TeamViewerConnection)
class TeamViewerConnectionAdmin(admin.ModelAdmin):
    list_display = ('name', 'base_url', 'is_active', 'last_test_status', 'last_tested_at', 'last_synced_at')
    readonly_fields = ('created_at', 'updated_at', 'last_tested_at', 'last_test_status', 'last_test_message', 'last_synced_at')
    exclude = ('api_token',)
