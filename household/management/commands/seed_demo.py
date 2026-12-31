"""Explicit local-only test accounts; never invoked by production startup."""

import json
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from household.integration_models import Webhook
from household.integrations import webhook_secret
from household.kernel import transaction_actor
from household.models import Household, Member
from household.template_catalog import TemplateInput, apply_templates


class Command(BaseCommand):
    help = "Create local demo accounts and output generated credentials as JSON. Refuses existing names."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo accounts can only be created in local debug mode")
        names = ["demo.owner", "demo.adult", "demo.viewer"]
        User = get_user_model()
        if User.objects.filter(username__in=names).exists():
            raise CommandError(
                "Demo accounts already exist. Keep the original .local/demo-credentials.json or use account password recovery."
            )
        home = Household.objects.create(name="Maple House", ai_provider="local", ai_model="qwen3:8b")
        credentials, members = [], []
        for username, name, role in zip(
            names, ["Alex", "Sam", "Taylor"], ["owner", "adult", "viewer"], strict=True
        ):
            password = secrets.token_urlsafe(18)
            user = User.objects.create_user(username=username, first_name=name, password=password)
            members.append(Member.objects.create(household=home, user=user, role=role))
            credentials.append({"username": username, "password": password, "name": name, "role": role})
        _, owner = transaction_actor(members[0])
        hook = Webhook.objects.create(
            household=home,
            created_by=owner,
            label="Local integration receiver",
            url="http://webhook-receiver:8090/events",
            events=["changes.committed"],
        )
        apply_templates(
            owner,
            TemplateInput(
                keys=["tasks", "shopping", "meals", "budget"],
                expected_version=0,
                idempotency_key="demo-household",
                with_samples=True,
            ),
        )
        # A second workspace demonstrates one account in multiple households.
        second = Household.objects.create(
            name="Weekend cabin", ai_provider="mock" if settings.HOUSEHOLD_ALLOW_SIMULATOR else "inherit"
        )
        Member.objects.create(household=second, user=members[0].user, role="owner")
        self.stdout.write(
            json.dumps(
                {
                    "household_id": str(home.id),
                    "household": home.name,
                    "users": credentials,
                    "webhook_id": str(hook.id),
                    "webhook_receiver_secret": webhook_secret(hook.id),
                },
                indent=2,
            )
        )
