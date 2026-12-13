from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.integrations.shift_activity import get_configured_client
from apps.integrations.shift_reports import record_day


class Command(BaseCommand):
    help = (
        'Record finished shift days (IST dates) for the shift activity reports, from SureMDM '
        'device logs. Use it to backfill days before reports existed; newer days are recorded '
        'automatically. Already recorded days are recalculated.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--from', dest='start', required=True, help='First shift date, YYYY-MM-DD')
        parser.add_argument('--to', dest='end', help='Last shift date, YYYY-MM-DD (default: --from)')

    def handle(self, *args, **options):
        start = parse_date(options['start'] or '')
        end = parse_date(options['end'] or '') if options['end'] else start
        if not start or not end or end < start:
            raise CommandError('Give valid --from and --to dates (YYYY-MM-DD), --to not before --from.')
        if end > timezone.localdate():
            raise CommandError('--to cannot be in the future.')
        client = get_configured_client()
        if client is None:
            raise CommandError('SureMDM is not configured.')
        day, total = start, 0
        while day <= end:
            saved = record_day(day, client)
            total += saved
            self.stdout.write(f'{day}: {saved} employee day(s) recorded')
            day += timedelta(days=1)
        self.stdout.write(self.style.SUCCESS(f'Done: {total} recorded.'))
