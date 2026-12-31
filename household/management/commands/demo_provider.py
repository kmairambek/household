from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from household.agent import validate_provider_selection
from household.models import Household


class Command(BaseCommand):
    help = "Select the provider for the local Maple House demo only"

    def add_arguments(self, parser):
        parser.add_argument("--provider", required=True, choices=["local", "mock"])
        parser.add_argument("--model", default="qwen3:8b")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("This command is only for local testing")
        model = "simulator-v1" if options["provider"] == "mock" else options["model"]
        validate_provider_selection(options["provider"], model)
        Household.objects.filter(
            name="Maple House", member__user__username="demo.owner", member__role="owner"
        ).update(ai_provider=options["provider"], ai_model=model)
        self.stdout.write("Demo assistant selection updated")
