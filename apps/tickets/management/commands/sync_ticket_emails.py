from django.core.management.base import BaseCommand, CommandError

from apps.tickets.email_import import TicketMailError, sync


class Command(BaseCommand):
    help = 'Create and update tickets from new IntelleTime emails.'

    def handle(self, *args, **options):
        try:
            result = sync()
        except TicketMailError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Tickets created: {result['created']}, updated: {result['updated']}")
