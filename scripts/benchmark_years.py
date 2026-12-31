"""Time what a family does most, with 10,000 and 90,000 saved entries. Everything is rolled back.

DATABASE_URL=postgresql://... uv run python scripts/benchmark_years.py [entries ...]
"""

import os
import random
import statistics
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.testing")
import django  # noqa: E402

django.setup()
from django.contrib.auth import get_user_model  # noqa: E402
from django.db import connection, transaction  # noqa: E402

from household.data_tools import ImportInput, export_rows, import_rows, search_rows  # noqa: E402
from household.kernel import describe, execute, transaction_actor, undo  # noqa: E402
from household.models import Household, Member, Resource  # noqa: E402
from household.queries import query_rows  # noqa: E402
from household_sdk.contracts import ChangeRequest, ReadQuery, UndoRequest  # noqa: E402

FIELDS = {"title": "text", "day": "date", "cost": "money", "tags": "tags", "place": "record"}
GROUPED = {"type_key": "thing", "aggregate": "sum", "aggregate_field": "cost"}
QUERIES = {
    "First page, newest first": {"order_by": "day", "descending": True},
    "Last page": {"order_by": "day", "offset": 1_000_000},
    "Text filter": {"where": [{"field": "title", "op": "contains", "value": "entry 77"}]},
    "Sum by month, all time": {**GROUPED, "group_by": {"field": "day", "bucket": "month"}},
    "Sum by tag, this year and last": {
        **GROUPED,
        "group_by": {"field": "tags"},
        "period": {"kind": "this_year", "field": "day"},
        "compare": "previous_period",
    },
    "Sum by linked entry": {**GROUPED, "group_by": {"field": "place"}},
}


def field(key, kind):
    return {
        "key": key,
        "label": key.title(),
        "kind": kind,
        **({"type_key": "place"} if kind == "record" else {}),
    }


def change(actor, operations):
    actor.household.refresh_from_db()
    request = {
        "expected_version": actor.household.version,
        "idempotency_key": uuid.uuid4().hex,
        "summary": "Benchmark",
        "operations": operations,
    }
    return execute(actor, ChangeRequest.model_validate(request))


def fill(actor, count):
    chance, today = random.Random(1), date.today()
    rows = []
    for n in range(count):
        data = {
            "title": f"Entry {n}",
            "day": (today - timedelta(days=chance.randint(0, 3650))).isoformat(),
            "cost": f"{chance.randint(1, 90000) / 100:.2f}",
            "tags": chance.sample(["home", "food", "car", "school", "garden", "travel"], 2),
            "place": f"place_{n % 200}",
        }
        body = {"type_key": "thing", "data": data, "visibility": "household"}
        rows.append(
            Resource(
                household=actor.household, owner=actor, kind="record", key=f"e_{n}", body=body, version=1
            )
        )
    for n in range(200):
        body = {"type_key": "place", "data": {"title": f"Place {n}"}, "visibility": "household"}
        rows.append(
            Resource(
                household=actor.household, owner=actor, kind="record", key=f"place_{n}", body=body, version=1
            )
        )
    Resource.objects.bulk_create(rows, batch_size=2000)
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(f"ANALYZE {Resource._meta.db_table}")


def measure(name, work, times=5):
    taken = []
    for _ in range(times):
        start = time.perf_counter()
        result = work()
        taken.append((time.perf_counter() - start) * 1000)
    print(f"| {name} | {statistics.median(taken):,.0f} | {max(taken):,.0f} |", flush=True)
    return result


def run(count):
    user = get_user_model().objects.create_user("benchmark_" + uuid.uuid4().hex)
    actor = Member.objects.create(
        user=user, household=Household.objects.create(name="Benchmark"), role="owner"
    )
    policy = {"read": "household", "write": "household"}
    place = {"label": "Place", "plural": "Places", "title_field": "title", "fields": [field("title", "text")]}
    thing = {"label": "Thing", "plural": "Things", "title_field": "title"}
    thing["fields"] = [field(key, kind) for key, kind in FIELDS.items()]
    change(
        actor,
        [
            {"op": "schema.put_type", "key": "place", "definition": {**place, "policy": policy}},
            {"op": "schema.put_type", "key": "thing", "definition": {**thing, "policy": policy}},
        ],
    )
    fill(actor, count)
    transaction_actor(actor)
    print(
        f"\n{connection.vendor}, {count:,} entries\n\n| Action | Median ms | Slowest ms |\n| --- | --- | --- |"
    )
    for name, query in QUERIES.items():
        read = ReadQuery(**{"type_key": "thing", "limit": 100, **query})
        measure(name, lambda read=read: query_rows(actor, read))
    measure("Search every collection", lambda: search_rows(actor, "entry 99"))
    measure("Open the app", lambda: describe(actor))
    keys = iter(range(10**6))

    def add():
        data = {"title": "New", "day": date.today().isoformat(), "cost": "1.00", "place": "place_1"}
        return change(
            actor,
            [{"op": "records.create", "key": f"new_{next(keys)}", "type_key": "thing", "data": data}],
        )

    measure("Save one entry", add)
    measure("Export to CSV", lambda: export_rows(actor, "thing"), times=1)
    rows = "\n".join(f"Row {n},2024-03-01,12.50,home,Place {n % 200}" for n in range(5000))
    actor.household.refresh_from_db()
    data = ImportInput(
        type_key="thing",
        csv="title,day,cost,tags,place\n" + rows,
        expected_version=actor.household.version,
        idempotency_key=uuid.uuid4().hex,
    )
    result = measure("Import 5,000 rows", lambda: import_rows(actor, data), times=1)
    request = UndoRequest(expected_version=result["version"], idempotency_key=uuid.uuid4().hex)
    measure("Undo that import", lambda: undo(actor, result["changes"][0]["id"], request), times=1)


if __name__ == "__main__":
    for size in [int(value) for value in sys.argv[1:]] or [10_000, 90_000]:
        with transaction.atomic():
            run(size)
            transaction.set_rollback(True)
