from django.db import migrations

TABLES = ("household_resource", "household_changeset", "household_notification", "household_agentturn")


def enable(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table in TABLES:
        schema_editor.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        schema_editor.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        schema_editor.execute(
            f'CREATE POLICY tenant_scope ON "{table}" '
            "USING (household_id::text = current_setting('household.tenant_id', true)) "
            "WITH CHECK (household_id::text = current_setting('household.tenant_id', true))"
        )


def disable(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table in TABLES:
        schema_editor.execute(f'DROP POLICY tenant_scope ON "{table}"')
        schema_editor.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')


class Migration(migrations.Migration):
    dependencies = [("household", "0001_initial")]
    operations = [migrations.RunPython(enable, disable)]
