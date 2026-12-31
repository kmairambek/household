from django.apps import AppConfig


class HouseholdConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "household"

    def ready(self):
        from . import (
            attachment_models,  # noqa: F401
            integration_events,  # noqa: F401
            query_sql,  # noqa: F401  Its functions are added to every new SQLite connection.
            telegram_events,  # noqa: F401
        )
