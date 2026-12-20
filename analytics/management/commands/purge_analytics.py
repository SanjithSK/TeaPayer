from datetime import date
from django.core.management.base import BaseCommand, CommandError
from analytics.services import purge_before_date


class Command(BaseCommand):
    help = "Purge analytics data (Visit, Event, DailyStats) before YYYY-MM-DD."

    def add_arguments(self, parser):
        parser.add_argument(
            "--before",
            required=True,
            help="Cutoff date in YYYY-MM-DD format.",
        )

    def handle(self, *args, **options):
        try:
            cutoff = date.fromisoformat(options["before"])
        except ValueError as exc:
            raise CommandError("Invalid date format. Use YYYY-MM-DD.") from exc

        v_del, e_del, d_del = purge_before_date(cutoff)
        self.stdout.write(
            self.style.SUCCESS(
                f"Purged before {cutoff}: {v_del} visits, {e_del} events, {d_del} daily stats."
            )
        )
