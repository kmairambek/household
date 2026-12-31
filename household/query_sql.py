"""Saved entries read with typed SQL, for PostgreSQL and for SQLite, which only tests use.

Every value from a request is a parameter. The only text put into a statement is a field key, and a key
is checked against the pattern of the contract first. A first step picks the entries this person may see
and gives their values real types. Later steps read only from it, so a value of another collection is
never converted.
"""

import json
import re
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from zoneinfo import ZoneInfo

from django.db import OperationalError, connection
from django.db.backends.signals import connection_created
from django.dispatch import receiver

from .models import Resource

KEY = re.compile(r"[a-z][a-z0-9_]{0,63}")
TABLE = Resource._meta.db_table
# What a list or chart puts in place of an entry the viewer may not read. Never a valid key.
UNSEEN = "__unseen__"


class Sql:
    """A piece of a statement together with its parameters."""

    def __init__(self, text, *params):
        self.text, self.params = text, list(params)

    def __add__(self, other):
        return Sql(self.text + other.text, *self.params, *other.params)


def sql(template, **parts):
    """Fill {names} in a template with other pieces and keep their parameters in order."""
    text, params = [], []
    for piece in re.split(r"(\{\w+\})", template):
        if piece.startswith("{") and piece.endswith("}"):
            part = parts[piece[1:-1]]
            text.append(part.text)
            params += part.params
        else:
            text.append(piece)
    return Sql("".join(text), *params)


def joined(separator, parts):
    parts = list(parts)
    return Sql(separator.join(part.text for part in parts), *(p for part in parts for p in part.params))


def every(parts):
    return joined(" AND ", [sql("({p})", p=part) for part in parts]) if parts else Sql("1 = 1")


def either(parts):
    return joined(" OR ", [sql("({p})", p=part) for part in parts]) if parts else Sql("1 = 0")


class Postgres:
    contains = "strpos({a}, {b}) > 0"
    stored = "AS MATERIALIZED"

    def value(self, key, kind, zone):
        text = f"(r.body->'data'->>'{key}')"
        if kind in ("number", "money"):
            return Sql(text + "::numeric")
        if kind == "boolean":
            return Sql(text + "::boolean")
        if kind == "datetime":
            return Sql(text + "::timestamptz")
        if kind in ("tags", "file"):
            return Sql(f"NULLIF(r.body->'data'->'{key}', 'null'::jsonb)")
        return Sql(text + ' COLLATE "C"')

    def day(self, key, kind, zone):
        if kind == "date":
            return Sql(f"(r.body->'data'->>'{key}') COLLATE \"C\"")
        moment = f"(r.body->'data'->>'{key}')::timestamptz"
        return Sql(f"to_char({moment} AT TIME ZONE %s, 'YYYY-MM-DD') COLLATE \"C\"", zone)

    def amount(self, key):
        return Sql(f"(r.body->'data'->>'{key}')::numeric")

    def top(self, name):
        return f"r.body->>'{name}'"

    def of_type(self, key):
        return Sql("r.body->'type_key' = %s::jsonb", json.dumps(key))  # As the index has it.

    def look_up(self, column, places):
        return sql("({p} ->> {c})::int", p=Sql("%s::jsonb", json.dumps(places)), c=column)

    def given(self, value, kind):
        if kind in ("number", "money"):
            return Sql("%s::numeric", str(value))
        if kind == "datetime":
            return Sql("%s::timestamptz", value)
        return Sql("%s::boolean" if kind == "boolean" else "%s::text", value)

    def fold(self, text):
        return sql('lower({t} COLLATE "und-x-icu")', t=text)

    def among(self, column, values):
        return sql("{c} = ANY(%s)", c=column) + Sql("", list(values))

    def items(self, column):
        return sql("jsonb_array_elements_text({c}) AS x(value)", c=column)

    def order_of_tags(self, column):
        return sql(
            "(SELECT string_agg({f}, chr(1) ORDER BY x.place) FROM jsonb_array_elements_text({c}) "
            'WITH ORDINALITY AS x(value, place)) COLLATE "C"',
            f=self.fold(Sql("x.value")),
            c=column,
        )

    each = "LEFT JOIN LATERAL {items} ON true"
    totals = {"sum": "sum(m.a)", "min": "min(m.a)", "max": "max(m.a)"}


class Sqlite:
    contains = "instr({a}, {b}) > 0"
    stored = "AS MATERIALIZED"

    @staticmethod
    def path(key):
        return f"""json_extract(r.body, '$."data"."{key}"')"""

    def value(self, key, kind, zone):
        if kind in ("number", "money"):
            return Sql(f"CAST({self.path(key)} AS REAL)")
        if kind == "datetime":
            return Sql(f"household_moment({self.path(key)})")
        return Sql(self.path(key))

    def day(self, key, kind, zone):
        if kind == "date":
            return Sql(self.path(key))
        return Sql(f"household_day({self.path(key)}, %s)", zone)

    def amount(self, key):
        return Sql(self.path(key))

    def top(self, name):
        return f"""json_extract(r.body, '$."{name}"')"""

    def of_type(self, key):
        return Sql(f"{self.top('type_key')} = %s", key)

    def look_up(self, column, places):
        return sql("household_place({c}, {p})", c=column, p=Sql("%s", json.dumps(places)))

    def given(self, value, kind):
        if kind in ("number", "money"):
            return Sql("CAST(%s AS REAL)", str(value))
        if kind == "datetime":
            return Sql("household_moment(%s)", value)
        return Sql("%s", value)

    def fold(self, text):
        return sql("household_fold({t})", t=text)

    def among(self, column, values):
        return sql("{c} IN (SELECT value FROM json_each(%s))", c=column) + Sql("", json.dumps(list(values)))

    def items(self, column):
        return sql("json_each({c}) AS x", c=column)

    def order_of_tags(self, column):
        return sql("household_tags({c})", c=column)

    each = "LEFT JOIN {items}"
    totals = {"sum": "household_sum(m.a)", "min": "household_min(m.a)", "max": "household_max(m.a)"}


class Total:
    """Exact totals in SQLite, whose own numbers would turn 0.10 + 0.20 into 0.30000000000000004."""

    def __init__(self):
        self.result = None

    def step(self, value):
        if value is not None:
            number = Decimal(str(value))
            self.result = number if self.result is None else self.merge(self.result, number)

    def finalize(self):
        return None if self.result is None else str(self.result)


@lru_cache(maxsize=8)
def read_places(text):
    return json.loads(text)


@receiver(connection_created)
def register_functions(sender, connection, **kwargs):
    if connection.vendor != "sqlite":
        return
    raw = connection.connection

    def on_text(function):
        return lambda value, *rest: None if value is None else function(value, *rest)

    for name, arguments, function in (
        ("household_fold", 1, lambda text: str(text).casefold()),
        ("household_moment", 1, lambda text: datetime.fromisoformat(text).timestamp()),
        (
            "household_day",
            2,
            lambda t, zone: datetime.fromisoformat(t).astimezone(ZoneInfo(zone)).date().isoformat(),
        ),
        ("household_place", 2, lambda key, places: read_places(places).get(key)),
        ("household_tags", 1, lambda text: "\x01".join(tag.casefold() for tag in json.loads(text))),
    ):
        raw.create_function(name, arguments, on_text(function), deterministic=True)
    for name, merge in (("sum", lambda a, b: a + b), ("min", min), ("max", max)):
        raw.create_aggregate(f"household_{name}", 1, type(name, (Total,), {"merge": staticmethod(merge)}))


def home(actor):
    """The household's id as this database stores it."""
    return Sql("%s", Resource._meta.get_field("household").get_db_prep_value(actor.household_id, connection))


def dialect():
    return Postgres() if connection.vendor == "postgresql" else Sqlite()


def fetch(statement):
    from .kernel import fail

    try:
        with connection.cursor() as cursor:
            cursor.execute(statement.text, statement.params)
            return cursor.fetchall()
    except OperationalError as error:
        # PostgreSQL stops a statement after five seconds, so one page cannot hold up a household.
        if getattr(error.__cause__, "sqlstate", "") != "57014":
            raise
        fail("query_budget", "This takes too long to add up. Choose a shorter period or fewer entries", 422)


def number(value):
    """Totals arrive as Decimal from PostgreSQL and as text from SQLite."""
    return None if value is None else Decimal(str(value))


class Entries:
    """The entries of one collection this person may see, with typed columns for the fields a query uses."""

    def __init__(self, actor, type_key, zone=""):
        from .kernel import adult

        self.db, self.zone = dialect(), str(zone)
        self.columns = [Sql("r.id AS id"), Sql("r.owner_id AS owner_id")]
        shared = Sql("%s, %s", "household", "adults") if adult(actor) else Sql("%s", "household")
        self.where = sql(
            f"r.household_id = {{home}} AND r.kind = 'record' AND NOT r.archived "
            f"AND {{type}} AND ({self.db.top('visibility')} IN ({{shared}}) "
            f"OR (r.owner_id = {{me}} AND {self.db.top('visibility')} = 'private'))",
            home=home(actor),
            type=self.db.of_type(type_key),
            shared=shared,
            me=Sql("%s", actor.pk),
        )

    def add(self, name, expression):
        self.columns.append(sql(f"{{e}} AS {name}", e=expression))

    def field(self, field, known=None):
        """A typed column v_<key>. Links also get place_<key>, their position in the order of their names."""
        key, kind = field["key"], field["kind"]
        if not KEY.fullmatch(key):
            raise ValueError("Unexpected field key")
        if known is None:
            return self.add(f"v_{key}", self.db.value(key, kind, self.zone))
        order = sorted(known, key=lambda item: (known[item].casefold(), item))
        raw = self.db.value(key, "text", self.zone)
        place = self.db.look_up(raw, {item: place for place, item in enumerate(order)})
        self.add(f"place_{key}", sql("COALESCE({p}, -1)", p=place))
        if kind != "record":
            return self.add(f"v_{key}", raw)
        # Someone who may not read the linked entry learns that something is there, and nothing more.
        hidden = f"CASE WHEN {{raw}} IS NOT NULL AND {{p}} IS NULL THEN '{UNSEEN}' ELSE {{raw}} END"
        self.add(f"v_{key}", sql(hidden, raw=raw, p=place))

    def step(self):
        """The first step of every statement: `WITH ... entries`."""
        return sql(
            f"entries {self.db.stored} (SELECT {{columns}} FROM {TABLE} r WHERE {{where}})",
            columns=joined(", ", self.columns),
            where=self.where,
        )
