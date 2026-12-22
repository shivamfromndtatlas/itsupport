from django.core.management.base import BaseCommand

from apps.inventory.warranty import sync_all_warranties


class Command(BaseCommand):
    help = (
        'Looks up the Dell / Lenovo warranty of every laptop and screen in the asset '
        'register (Dell through the TechDirect API, Lenovo through its support site). '
        'Intended to run on a schedule, e.g. weekly from Windows Task Scheduler.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--only-missing', action='store_true', help='Skip devices that already have a warranty.')

    def handle(self, *args, **options):
        summary = sync_all_warranties(only_missing=options['only_missing'])
        self.stdout.write(
            f"Checked {summary['total']} devices: {summary['succeeded']} found, {summary['failed']} failed "
            f"(Dell {summary['dell']['succeeded']}/{summary['dell']['total']}, "
            f"Lenovo {summary['lenovo']['succeeded']}/{summary['lenovo']['total']})."
        )
