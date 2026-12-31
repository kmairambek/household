from django.core.management.base import BaseCommand
from django.db import transaction

from household.models import Household


class Command(BaseCommand):
    help = "Operator-only cloud disclosure switch. The agent cannot call this command."

    def add_arguments(self, parser):
        parser.add_argument("household_id")
        parser.add_argument("mode", choices=["enable", "disable"])

    @transaction.atomic
    def handle(self, *args, **options):
        home = Household.objects.select_for_update().get(pk=options["household_id"])
        home.cloud_enabled = options["mode"] == "enable"
        home.save(update_fields=["cloud_enabled"])
        self.stdout.write(f"Cloud disclosure {options['mode']}d for household {home.id}")
