from django.core.management.base import BaseCommand

from apps.integrations.google_workspace_drive import start_scan


class Command(BaseCommand):
    help = (
        'Scans Google Drive sharing across every connected Google Workspace domain (each user\'s '
        'owned files and every shared drive) and replaces the list shown on the portal\'s Drive '
        'sharing page. Runs in the foreground; intended for a recurring schedule such as Windows '
        'Task Scheduler.'
    )

    def handle(self, *args, **options):
        scan, created = start_scan(background=False)
        if not created:
            self.stdout.write(self.style.WARNING(f'Scan {scan.pk} is already running; skipping.'))
            return
        for problem in scan.errors:
            self.stdout.write(self.style.WARNING(f'{problem["target"]}: {problem["error"]}'))
        if scan.status == 'completed':
            self.stdout.write(self.style.SUCCESS(
                f'Scanned {scan.users_scanned} users and {scan.shared_drives_scanned} shared drives: '
                f'{scan.shares_found} sharing entries.'
            ))
        else:
            self.stderr.write(self.style.ERROR(f'Scan failed: {scan.message}'))
