from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from household.localization import household_defaults
from household.models import Household, Member


class Command(BaseCommand):
    help = "Create a household owner, or add a member. Password is read from stdin, never command arguments."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--name", required=True)
        parser.add_argument("--household", default="Our household")
        parser.add_argument("--household-id")
        parser.add_argument("--role", choices=["adult", "member", "viewer"], default="member")
        parser.add_argument("--password-stdin", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        import sys

        first = not get_user_model().objects.exists()
        user = get_user_model()(username=options["username"], first_name=options["name"], is_staff=first)
        if get_user_model().objects.filter(username=user.username).exists():
            raise CommandError("Username already exists; no changes made")
        password = sys.stdin.readline().rstrip("\n") if options["password_stdin"] else getpass("Password: ")
        validate_password(password, user)
        user.set_password(password)
        user.save()
        if options["household_id"]:
            home = Household.objects.get(pk=options["household_id"])
            role = options["role"]
        else:
            home = Household.objects.create(name=options["household"], **household_defaults())
            role = "owner"
        Member.objects.create(user=user, household=home, role=role)
        self.stdout.write(self.style.SUCCESS(f"Created {role}. Household: {home.id}"))
