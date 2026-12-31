from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Let an account see how this installation is doing, or take that back. It gives no access to data."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--remove", action="store_true")

    def handle(self, *args, **options):
        found = get_user_model().objects.filter(username=options["username"], is_active=True)
        if not found.update(is_staff=not options["remove"]):
            raise CommandError("There is no active account with this username")
        self.stdout.write(self.style.SUCCESS("Done"))
