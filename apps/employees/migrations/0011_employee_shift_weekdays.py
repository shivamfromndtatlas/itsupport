import apps.employees.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('employees', '0010_employee_shift'),
    ]

    operations = [
        # Existing employees get the default, Mon-Fri.
        migrations.AddField(
            model_name='employee',
            name='shift_weekdays',
            field=models.JSONField(blank=True, default=apps.employees.models.default_shift_weekdays),
        ),
    ]
