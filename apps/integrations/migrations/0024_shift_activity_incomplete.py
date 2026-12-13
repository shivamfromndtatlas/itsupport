from django.db import migrations

# Shift completed now means 8+ active hours in the shift (SHIFT_REQUIRED_ACTIVE_HOURS);
# days recorded before that were all "completed" once the shift had ended.
REQUIRED_ACTIVE_MINUTES = 8 * 60


def mark_incomplete(apps, schema_editor):
    ShiftActivityDay = apps.get_model('integrations', 'ShiftActivityDay')
    ShiftActivityDay.objects.filter(status='completed', active_minutes__lt=REQUIRED_ACTIVE_MINUTES).update(status='incomplete')


def unmark_incomplete(apps, schema_editor):
    ShiftActivityDay = apps.get_model('integrations', 'ShiftActivityDay')
    ShiftActivityDay.objects.filter(status='incomplete').update(status='completed')


class Migration(migrations.Migration):

    dependencies = [
        ('integrations', '0023_shift_activity_outside'),
    ]

    operations = [
        migrations.RunPython(mark_incomplete, unmark_incomplete),
    ]
