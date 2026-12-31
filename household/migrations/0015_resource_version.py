from django.db import migrations, models


def start_at_household_version(apps, schema_editor):
    """A save prepared before the upgrade must still notice changes made since it was read."""
    connection = schema_editor.connection
    for home in apps.get_model("household", "Household").objects.only("id", "version").iterator():
        if connection.vendor == "postgresql":
            # Row security is forced, so each household's rows are visible only in its own scope.
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home.id)])
        apps.get_model("household", "Resource").objects.filter(household_id=home.id).update(
            version=home.version
        )


class Migration(migrations.Migration):
    dependencies = [("household", "0014_cloud_record_consent")]

    operations = [
        migrations.AddField(
            model_name="resource",
            name="version",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.RunPython(start_at_household_version, migrations.RunPython.noop),
    ]
