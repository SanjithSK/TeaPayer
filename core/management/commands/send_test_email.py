from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from core.email_service import send_email_task


class Command(BaseCommand):
    help = "Send a test email to verify ChaiRound's .env email configuration."

    def add_arguments(self, parser):
        parser.add_argument("address", help="Recipient email address")

    def handle(self, *args, **options):
        address = options["address"].strip()
        try:
            validate_email(address)
        except ValidationError as exc:
            raise CommandError("Please provide a valid email address.") from exc

        ok = send_email_task(
            address,
            "ChaiRound Test Email",
            "Namaste! Your ChaiRound email configuration is working.",
        )
        if ok:
            self.stdout.write(self.style.SUCCESS(f"Test email sent to {address}."))
        else:
            raise CommandError("Failed to send test email. Check logs and .env settings.")
