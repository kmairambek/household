from django.apps import AppConfig


class HouseholdConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "household"

    def ready(self):
        from . import (
            attachment_models,  # noqa: F401
            integration_events,  # noqa: F401
            telegram_events,  # noqa: F401
        )
