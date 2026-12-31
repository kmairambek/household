from django.conf import settings
from django.db import migrations


def forwards(apps, schema_editor):
    """In an installation with one household, its owners are the people who run it."""
    connection = schema_editor.connection
    in_use = apps.get_model("household", "Household").objects.filter(deleted_at__isnull=True)
    homes = list(in_use.values_list("id", flat=True)[:2])
    if len(homes) != 1:
        return  # With several, the server decides: manage.py operator USERNAME
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(homes[0])])
    owners = apps.get_model("household", "Member").objects.filter(
        household_id=homes[0], role="owner", is_active=True
    )
    users = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    users.objects.filter(pk__in=list(owners.values_list("user_id", flat=True)), is_active=True).update(
        is_staff=True
    )


class Migration(migrations.Migration):
    dependencies = [
        ("household", "0018_contract_one"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
