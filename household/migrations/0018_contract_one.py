"""Contract 1.0 has one way to write a period, a group and a chart. Saved items and their history follow."""

from django.db import migrations


def query(body):
    body = dict(body)
    field, daily = body.pop("date_field", None), body.pop("group_by_day", False)
    if body.get("period") == "current_month":
        body["period"] = {"kind": "this_month", "field": field}
    if daily:
        body["group_by"] = {"field": field, "bucket": "day", "top": 12, "others": True}
    return body


def page(body):
    chart = {"kind": "chart", "chart": {"type": "bar", "target": None, "show_values": True}}
    return {
        **body,
        "components": [
            {**block, **chart} if block.get("kind") == "daily_totals" else block
            for block in body.get("components", [])
        ],
    }


REWRITE = {"query": query, "page": page}


def rewritten(changes):
    """Undo puts back what a change replaced, so the history has to use today's words too."""
    result = []
    for item in changes:
        if item["kind"] in REWRITE:
            item = {
                **item,
                **{
                    side: {**item[side], "body": REWRITE[item["kind"]](item[side]["body"])}
                    for side in ("before", "after")
                    if item.get(side)
                },
            }
        result.append(item)
    return result


def forwards(apps, schema_editor):
    connection = schema_editor.connection
    for home in apps.get_model("household", "Household").objects.only("id").iterator():
        if connection.vendor == "postgresql":
            # Row security is forced, so each household's rows are visible only in its own scope.
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('household.tenant_id', %s, true)", [str(home.id)])
        items = apps.get_model("household", "Resource").objects.filter(household_id=home.id)
        for item in items.filter(kind__in=REWRITE).iterator(chunk_size=200):
            body = REWRITE[item.kind](item.body)
            if body != item.body:
                items.filter(pk=item.pk).update(body=body)
        history = apps.get_model("household", "ChangeSet").objects.filter(household_id=home.id)
        for change in history.only("id", "changes").iterator(chunk_size=200):
            changes = rewritten(change.changes)
            if changes != change.changes:
                history.filter(pk=change.pk).update(changes=changes)


class Migration(migrations.Migration):
    dependencies = [("household", "0017_files_and_uploads")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
