from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("household", "0009_private_files")]

    operations = [
        migrations.AddField(
            model_name="household",
            name="deleted_at",
            field=models.DateTimeField(null=True, db_index=True),
        ),
        migrations.AddField(
            model_name="userpreference",
            name="last_export_at",
            field=models.DateTimeField(null=True),
        ),
    ]
