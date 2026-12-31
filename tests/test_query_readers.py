"""The SQL reader gives the same answers as the plain Python one, on both databases.

Entries and queries are made up at random from a fixed seed, for people with different permissions.
"""

import random
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.utils import timezone
from pydantic import ValidationError
from reference_reader import query_rows as reference
from test_kernel import apply

from household.kernel import KernelError
from household.models import Household, Member, Resource
from household.queries import OPERATORS, ORDERED, query_rows
from household.query_sql import Sql, fetch
from household.references import member_key
from household_sdk.contracts import ReadQuery

KINDS = {
    "title": "text",
    "note": "text",
    "size": "number",
    "cost": "money",
    "day": "date",
    "moment": "datetime",
    "done": "boolean",
    "room": "choice",
    "labels": "tags",
    "site": "link",
    "who": "member",
    "place": "record",
    "photo": "file",
}
WORDS = ["Ёжик", "ёжик лес", "apple", "Apple", "Zebra", "banana split", "", "100%", "a_b", "'quoted'", "日本"]
TAGS = ["Heavy", "heavy metal", "Дача", "small", "blue", "x"]
ZONE = "Asia/Bishkek"


def field(key, kind):
    extra = {"choice": {"options": ["Loft", "attic", "Кухня"]}, "record": {"type_key": "spot"}}
    return {"key": key, "label": key.title(), "kind": kind, **extra.get(kind, {})}


@pytest.fixture
def home(owner):
    """Three people, forty places of which some are private, and three hundred entries."""
    chance = random.Random(7)
    Household.objects.filter(pk=owner.household_id).update(timezone=ZONE)
    owner.household.refresh_from_db()
    people = [owner]
    for role in ("adult", "viewer"):
        user = get_user_model().objects.create_user(role, first_name=role.title())
        people.append(Member.objects.create(user=user, household=owner.household, role=role))
    policy = {"read": "household", "write": "household"}
    spot = {"label": "Spot", "plural": "Spots", "title_field": "title", "fields": [field("title", "text")]}
    thing = {"label": "Thing", "plural": "Things", "title_field": "title"}
    thing["fields"] = [field(key, kind) for key, kind in KINDS.items()]
    apply(
        owner,
        [
            {"op": "schema.put_type", "key": "spot", "definition": {**spot, "policy": policy}},
            {"op": "schema.put_type", "key": "thing", "definition": {**thing, "policy": policy}},
        ],
    )
    today = timezone.localdate()

    def saved(kind_key, key, data, owner_index, visibility):
        body = {"type_key": kind_key, "data": data, "visibility": visibility}
        return Resource(
            household=owner.household, kind="record", key=key, owner=people[owner_index], body=body, version=1
        )

    def scope():
        return chance.choice(["household", "household", "adults", "private"])

    rows = [
        saved("spot", f"spot_{n}", {"title": f"{chance.choice(WORDS)} {n % 9}"}, n % 3, scope())
        for n in range(40)
    ]
    for n in range(300):
        moment = timezone.now() + timedelta(minutes=chance.randint(-600_000, 40_000))
        zone = timezone.get_fixed_timezone(chance.choice([-480, 0, 360]))
        values = {
            "title": chance.choice(WORDS) + str(n % 5),
            "note": chance.choice(WORDS),
            "size": chance.choice([0, 1, 2, 2.0, -3, 0.1, 0.2, 1e15, 12.5]),
            "cost": chance.choice(["0.10", "0.20", "5", "5.0", "-3.25", "1000000000000"]),
            "day": (today + timedelta(days=chance.randint(-420, 30))).isoformat(),
            "moment": moment.astimezone(zone).isoformat(),
            "done": chance.choice([True, False]),
            "room": chance.choice(["Loft", "attic", "Кухня"]),
            "labels": chance.sample(TAGS, chance.randint(1, 3)),
            "site": chance.choice(["https://A.example/x", "https://b.example"]),
            "who": member_key(chance.choice(people)),
            "place": f"spot_{chance.randint(0, 44)}",
            "photo": [f"file_{n}"],
        }
        data = {k: v for k, v in values.items() if k == "title" or chance.random() > 0.2}
        rows.append(saved("thing", f"thing_{n}", data, chance.randint(0, 2), scope()))
    Resource.objects.bulk_create(rows)
    return people


def some_value(chance, key, people):
    kind = KINDS[key]
    return {
        "text": chance.choice(["ёЖ", "apple", "Z", "%", "_", "'", "e1", ""]),
        "number": chance.choice([0, 2, 0.1, -3]),
        "money": chance.choice(["5.00", "0.1", "-3.25"]),
        "date": (timezone.localdate() - timedelta(days=chance.randint(0, 300))).isoformat(),
        "datetime": (timezone.now() - timedelta(days=chance.randint(0, 300))).isoformat(),
        "boolean": chance.choice([True, False]),
        "choice": chance.choice(["Loft", "Кухня"]),
        "tags": chance.choice(["heavy", "ДАЧА", " blue "]),
        "link": "https://b.example",
        "member": member_key(chance.choice(people)),
        "record": f"spot_{chance.randint(0, 39)}",
        "file": None,
    }[kind]


def some_query(chance, people):
    where = []
    for key in chance.sample(sorted(KINDS), chance.choice([0, 1, 1, 2])):
        op = chance.choice(OPERATORS.get(KINDS[key], ORDERED))
        if op == "is_empty":
            value = chance.choice([True, False, None])
        elif op == "in":
            value = [some_value(chance, key, people) for _ in range(2)] + chance.choice([[], [None]])
        elif op == "contains":
            value = {"record": "ёж", "link": "A.EXAMPLE"}.get(KINDS[key]) or some_value(chance, key, people)
        else:
            value = chance.choice([None, *[some_value(chance, key, people)] * 5])
        where.append({"field": key, "op": op, "value": value})
    aggregate = chance.choice([None, "count", "sum", "avg", "min", "max"])
    query = {"type_key": "thing", "where": where, "aggregate": aggregate}
    query.update(limit=chance.choice([1, 7, 200]), offset=chance.choice([0, 0, 5, 150]))
    if aggregate not in (None, "count"):
        query["aggregate_field"] = chance.choice(["size", "cost"])
    if chance.random() < 0.8:
        order = chance.choice([key for key in KINDS if key != "photo"])
        query.update(order_by=order, descending=chance.random() < 0.5)
    if chance.random() < 0.5:
        spans = ["this_week", "last_month", "last_90_days", "this_year", "last_12_months", "all_time"]
        query["period"] = {"kind": chance.choice(spans), "field": chance.choice(["day", "moment"])}
        if aggregate and query["period"]["kind"] != "all_time" and chance.random() < 0.6:
            query["compare"] = "previous_period"
    if aggregate and chance.random() < 0.7:
        by = chance.choice(["title", "done", "room", "labels", "who", "place", "day", "moment"])
        bucket = chance.choice(["day", "week", "month", "year"]) if by in ("day", "moment") else None
        query["group_by"] = {"field": by, "bucket": bucket, "top": chance.choice([1, 3, 12])}
    return query


def plain(value):
    """Compare amounts as numbers. A tag is written the way one of its entries writes it."""
    return Decimal(value) if isinstance(value, str) else value


def comparable(result):
    groups = [
        (g["key"], g["label"].casefold(), plain(g["value"]), g["count"]) for g in result.get("groups", [])
    ]
    return {
        **result,
        "value": plain(result["value"]),
        "previous_value": plain(result.get("previous_value")),
        "groups": groups,
        "series": [(s["date"], plain(s["value"]), s["count"]) for s in result.get("series", [])],
    }


def answer(read, actor, query, cloud):
    try:
        return comparable(read(actor, query, cloud))
    except KernelError as error:
        return (error.code, error.message)


@pytest.mark.parametrize("seed", range(8))
def test_both_readers_agree(home, seed):
    chance, compared, busy = random.Random(seed), 0, 0
    for _ in range(90):
        raw = some_query(chance, home)
        try:
            query = ReadQuery.model_validate(raw)
        except ValidationError:
            continue
        actor, cloud = chance.choice(home), chance.random() < 0.2
        expected = answer(reference, actor, query, cloud)
        assert answer(query_rows, actor, query, cloud) == expected, raw
        compared += 1
        busy += isinstance(expected, dict) and expected["total"] > 0
    assert compared > 70 and busy > 35


def test_a_collection_with_years_of_entries_is_added_up_in_the_database(home):
    owner = home[0]
    rows = [
        Resource(
            household=owner.household,
            kind="record",
            key=f"old_{n}",
            owner=owner,
            version=1,
            body={
                "type_key": "thing",
                "data": {"title": f"Old {n:05}", "cost": "0.10"},
                "visibility": "household",
            },
        )
        for n in range(5000)
    ]
    Resource.objects.bulk_create(rows)
    where = [{"field": "title", "op": "contains", "value": "old "}]
    query = {"type_key": "thing", "where": where, "aggregate": "sum", "aggregate_field": "cost"}
    result = query_rows(owner, ReadQuery(**query, order_by="title", limit=2, offset=4999))
    assert (result["total"], Decimal(result["value"]), result["truncated"]) == (5000, Decimal(500), False)
    assert [row["body"]["data"]["title"] for row in result["rows"]] == ["Old 04999"]


def test_a_query_that_takes_too_long_says_what_to_do(db):
    class Stopped(Exception):
        sqlstate = "57014"

    stopped = OperationalError("canceling statement due to statement timeout")
    stopped.__cause__ = Stopped()
    with patch("household.query_sql.connection") as connection:
        connection.cursor.side_effect = stopped
        with pytest.raises(KernelError, match="shorter period") as caught:
            fetch(Sql("SELECT 1"))
    assert (caught.value.code, caught.value.status) == ("query_budget", 422)
