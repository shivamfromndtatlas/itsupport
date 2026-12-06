from django.db import migrations


def mark_allocated_assets_assigned(apps, schema_editor):
    """Repair assets that hold an active allocation but still read 'available'.

    Asset.save() used to re-derive `status` from the stale "Availability
    Status" attribute, so allocating an asset left it marked available (and
    allocatable again). Set both the status and the attribute to the
    assigned values for every asset that is actually held.
    """
    Asset = apps.get_model('inventory', 'Asset')
    AssetAllocation = apps.get_model('allocation', 'AssetAllocation')
    held_ids = AssetAllocation.objects.filter(status='active').values_list('asset_id', flat=True)
    for asset in Asset.objects.filter(pk__in=list(held_ids), status='available'):
        values = dict(asset.attribute_values or {})
        values['10'] = 'Issued'
        values['Availability Status'] = 'Issued'
        Asset.objects.filter(pk=asset.pk).update(status='assigned', attribute_values=values)


class Migration(migrations.Migration):

    dependencies = [
        ('allocation', '0003_licenseallocation_asset_and_more'),
        ('inventory', '0009_assetsupportinfo'),
    ]

    operations = [
        # Not reversible in a meaningful way: the old values were wrong.
        migrations.RunPython(mark_allocated_assets_assigned, migrations.RunPython.noop),
    ]
