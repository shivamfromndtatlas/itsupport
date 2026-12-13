from django.core.management.base import BaseCommand, CommandError

from apps.integrations.shift_activity import run_inactivity_check
from apps.integrations.shift_reports import record_pending_if_due


class Command(BaseCommand):
    help = (
        'Check SureMDM for employees whose device has been offline for 30+ minutes '
        'during their shift, and open/resolve dashboard inactivity alerts. '
        'Schedule it every 5 minutes so alerts are raised even when nobody has the dashboard open.'
    )

    def handle(self, *args, **options):
        summary = run_inactivity_check()
        if summary['error']:
            raise CommandError(summary['error'])
        self.stdout.write(
            f"On shift: {summary['on_shift']}, tracked: {summary['tracked']}, "
            f"alerts opened: {summary['opened']}, resolved: {summary['resolved']}"
        )
        recorded = record_pending_if_due()
        if recorded:
            self.stdout.write(f'Recorded {recorded} finished shift day(s) for reports.')
