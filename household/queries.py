"""What a query means: who may ask it, its periods and groups. The entries are read with typed SQL."""

import json
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from .query_sql import TABLE, UNSEEN, Entries, Sql, either, every, fetch, home, joined, number, sql


def shift_month(day, months):
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def period_bounds(kind, today):
    week = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    if kind == "all_time":
        return None, None
    if kind == "this_week":
        return week, week + timedelta(days=7)
    if kind == "last_week":
        return week - timedelta(days=7), week
    if kind == "this_month":
        return month, shift_month(month, 1)
    if kind == "last_month":
        return shift_month(month, -1), month
    if kind == "this_year":
        return date(today.year, 1, 1), date(today.year + 1, 1, 1)
    if kind == "last_12_months":
        return shift_month(month, -11), shift_month(month, 1)
    days = {"last_7_days": 7, "last_30_days": 30, "last_90_days": 90}[kind]
    return today - timedelta(days=days - 1), today + timedelta(days=1)


def previous_bounds(kind, start, end):
    if kind in ("this_month", "last_month"):
        return shift_month(start, -1), start
    if kind == "last_12_months":
        return shift_month(start, -12), start
    if kind == "this_year":
        return date(start.year - 1, 1, 1), start
    return start - (end - start), start


def bucket_start(day, bucket):
    if bucket == "week":
        return day - timedelta(days=day.weekday())
    if bucket == "month":
        return day.replace(day=1)
    if bucket == "year":
        return day.replace(month=1, day=1)
    return day


def bucket_label(key, bucket):
    """2026 for a year and 2026-03 for a month. The key keeps the whole first day."""
    return key[: {"year": 4, "month": 7}.get(bucket, 10)]


def next_bucket(day, bucket):
    # Stored ISO dates include year 9999. Stop at the representable boundary.
    if day.year == 9999 and (
        bucket == "year"
        or bucket == "month"
        and day.month == 12
        or day == date.max
        or bucket == "week"
        and (date.max - day).days < 7
    ):
        return date.max
    if bucket == "month":
        return shift_month(day, 1)
    if bucket == "year":
        return date(day.year + 1, 1, 1)
    return day + timedelta(days=7 if bucket == "week" else 1)


def query_fields(query):
    return {p.field for p in query.where} | {
        key
        for key in (
            query.order_by,
            query.aggregate_field,
            query.period.field if query.period else None,
            query.group_by.field if query.group_by else None,
        )
        if key
    }


# Which comparisons make sense for a kind of field. Every other kind accepts all but `contains`.
OPERATORS = {
    "text": ("eq", "ne", "lt", "lte", "gt", "gte", "contains", "in", "is_empty"),
    "link": ("eq", "ne", "contains", "in", "is_empty"),
    "tags": ("eq", "ne", "contains", "in", "is_empty"),
    "record": ("eq", "ne", "contains", "in", "is_empty"),
    "member": ("eq", "ne", "in", "is_empty"),
    "boolean": ("eq", "ne", "in", "is_empty"),
    "file": ("is_empty",),
}
ORDERED = ("eq", "ne", "lt", "lte", "gt", "gte", "in", "is_empty")
GROUPED = ("choice", "text", "boolean", "date", "datetime", "tags", "member", "record")


def check_operand(field, pred):
    """The value fits the field. For tags it is one tag; `contains` takes part of the text or title."""
    from .kernel import fail, validate_value

    kind = field["kind"]
    if pred.op not in OPERATORS.get(kind, ORDERED):
        fail("invalid_query", f"{pred.op} cannot be used with a {kind} field")
    for value in pred.value if pred.op == "in" else [pred.value]:
        if pred.op == "contains" or kind == "tags" and value is not None:
            if not isinstance(value, str) or not value.strip():
                fail("invalid_query", f"{pred.op} needs a text value")
        else:
            # An earlier filter still works after the limits of a number change.
            validate_value({**field, "required": False, "min": None, "max": None}, value)


def validate_query(actor, query):
    from .kernel import fail, field_visible, get_resource, require_read

    typ = get_resource(actor, "type", query.type_key)
    require_read(actor, typ)
    fields = {field["key"]: field for field in typ.body["fields"]}
    for key in query_fields(query):
        if (
            key not in fields
            or fields[key]["read"] == "private"
            or not field_visible(actor, fields[key], typ.owner_id)
        ):
            fail("invalid_query", "Query references an unavailable field")
    if query.aggregate in ("sum", "avg", "min", "max"):
        if not query.aggregate_field or fields[query.aggregate_field]["kind"] not in ("money", "number"):
            fail("invalid_query", "Numeric aggregation requires a numeric aggregate_field")
    elif query.aggregate_field:
        fail("invalid_query", "aggregate_field requires a numeric aggregate")
    if query.period and fields[query.period.field]["kind"] not in ("date", "datetime"):
        fail("invalid_query", "Periods require a date or datetime field")
    if query.group_by:
        kind = fields[query.group_by.field]["kind"]
        if kind not in GROUPED:
            fail("invalid_query", "Group by a categorical or date field")
        if (kind in ("date", "datetime")) != bool(query.group_by.bucket):
            fail("invalid_query", "Date grouping requires a bucket; categorical grouping cannot use one")
    if query.order_by and fields[query.order_by]["kind"] == "file":
        fail("invalid_query", "Entries cannot be sorted by a file")
    for pred in query.where:
        if pred.op != "is_empty":
            check_operand(fields[pred.field], pred)
    return typ


def filters_of(db, fields, names, where):
    return [condition(db, fields[pred.field], pred, names.get(pred.field, {})) for pred in where]


def condition(db, field, pred, names):
    """One comparison. An empty value equals only an empty value, and is never smaller or larger."""
    kind, column, values = field["kind"], Sql(f"e.v_{field['key']}"), pred.value
    empty = sql("{c} IS NULL", c=column)
    if pred.op == "is_empty":
        blank = sql("{c} = ''", c=column) if kind in ("text", "choice", "link") else None
        found = either([empty, blank] if blank else [empty])
        return sql("NOT ({f})", f=found) if values is False else found
    if kind == "tags":
        wanted = values if pred.op == "in" else [values]
        named = [db.fold(Sql("%s", tag.strip())) for tag in wanted if tag]
        tests = [empty] if len(named) < len(wanted) else []
        if named:
            tests.append(
                sql(
                    "EXISTS (SELECT 1 FROM {items} WHERE {tag} IN ({named}))",
                    items=db.items(column),
                    tag=db.fold(Sql("x.value")),
                    named=joined(", ", named),
                )
            )
        return sql("NOT ({f})", f=either(tests)) if pred.op == "ne" else either(tests)
    if kind == "record" and pred.op == "contains":
        part = values.casefold()
        return db.among(column, [key for key, name in names.items() if part in name.casefold()])
    if pred.op == "contains":
        text = db.fold(Sql("%s", values))
        return sql(db.contains, a=db.fold(column), b=text)
    if pred.op == "in":
        given = [db.given(value, kind) for value in values if value is not None]
        tests = [empty] if len(given) < len(values) else []
        if given:
            tests.append(sql("{c} IN ({given})", c=column, given=joined(", ", given)))
        return either(tests)
    if values is None:
        return {"eq": empty, "ne": sql("NOT ({e})", e=empty)}.get(pred.op, Sql("1 = 0"))
    given = db.given(values, kind)
    if pred.op == "ne":
        return sql("({c} IS NULL OR {c2} <> {v})", c=column, c2=column, v=given)
    sign = {"eq": "=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[pred.op]
    return sql(f"{{c}} {sign} {{v}}", c=column, v=given)


class Measure:
    """How many entries, how many of them have an amount, and their total, smallest or largest one."""

    def __init__(self, aggregate, rows=0, amounts=0, amount=None):
        self.aggregate, self.rows, self.amounts, self.amount = aggregate, rows, amounts, number(amount)

    @staticmethod
    def columns(db, aggregate, when=None):
        """The three columns of a statement over `m` that make one measure."""
        kind = {"min": "min", "max": "max"}.get(aggregate, "sum")
        numeric = aggregate not in (None, "count")
        columns = ["count(*)", "count(m.a)" if numeric else "0", db.totals[kind] if numeric else "NULL"]
        if when is None:
            return Sql(", ".join(columns))
        chosen = [sql(f"{c} FILTER (WHERE {{when}})", when=when) if "(" in c else Sql(c) for c in columns]
        return joined(", ", chosen)

    def __add__(self, other):
        amounts = [m.amount for m in (self, other) if m.amount is not None]
        merge = {"min": min, "max": max}.get(self.aggregate, sum)
        amount = merge(amounts) if amounts else None
        return Measure(self.aggregate, self.rows + other.rows, self.amounts + other.amounts, amount)

    @property
    def value(self):
        if self.aggregate == "count":
            return self.rows
        if self.aggregate is None:
            return None
        if self.aggregate == "sum":
            return str(self.amount if self.amount is not None else Decimal(0))
        if self.amount is None:
            return None
        return str(self.amount / self.amounts if self.aggregate == "avg" else self.amount)


def prepared(actor, query, cloud=False):
    """Check the query for this person and describe its entries as SQL."""
    from .kernel import fail, field_visible, readable
    from .references import choices

    typ = validate_query(actor, query)
    if not readable(actor, typ, cloud):
        fail("forbidden", "This type cannot be disclosed to the provider", 403)
    fields = {field["key"]: field for field in typ.body["fields"]}
    used = sorted(query_fields(query))
    if any(not field_visible(actor, fields[key], typ.owner_id, cloud) for key in used):
        fail("forbidden", "Query references a sealed field", 403)
    # What this person calls the people and entries this query compares, sorts or groups by.
    names = {key: choices(actor, fields[key], cloud) for key in used if fields[key]["kind"] in LINKED}
    entries = Entries(actor, query.type_key, actor.household.timezone)
    for key in used:
        entries.field(fields[key], names.get(key))
    if query.aggregate_field:
        entries.add("a", entries.db.amount(query.aggregate_field))
    if query.period:
        dated = fields[query.period.field]
        entries.add("p", entries.db.day(dated["key"], dated["kind"], entries.zone))
    if query.group_by:
        grouped = fields[query.group_by.field]
        if query.group_by.bucket:
            entries.add("g", entries.db.day(grouped["key"], grouped["kind"], entries.zone))
    return typ, fields, names, entries, filters_of(entries.db, fields, names, query.where)


LINKED = ("record", "member")


def in_days(start, end):
    if start is None:
        return Sql("1 = 1")
    return Sql("m.p >= %s AND m.p < %s", start.isoformat(), end.isoformat())


def in_order(db, fields, query):
    """Missing values always go last, in either direction, and equal ones keep the order they were added in."""
    if not query.order_by:
        return Sql("m.id")
    key, kind = query.order_by, fields[query.order_by]["kind"]
    column = Sql(f"m.v_{key}")
    by = Sql(f"m.place_{key}") if kind in LINKED else db.order_of_tags(column) if kind == "tags" else column
    direction = "DESC" if query.descending else "ASC"
    return sql(f"CASE WHEN {{c}} IS NULL THEN 1 ELSE 0 END, {{by}} {direction}, m.id", c=column, by=by)


def query_rows(actor, query, cloud=False):
    from .references import add_titles

    typ, fields, names, entries, where = prepared(actor, query, cloud)
    db = entries.db
    today = timezone.localdate(timezone=ZoneInfo(actor.household.timezone))
    start, end = period_bounds(query.period.kind, today) if query.period else (None, None)
    now = in_days(start, end)
    base = sql(
        "WITH {entries}, m AS (SELECT * FROM entries e WHERE {where})",
        entries=entries.step(),
        where=every(where),
    )

    def over(what, when=now, also=None, each="", rest=Sql("")):
        """Read from the entries this query matches, in its period unless `when` says otherwise."""
        when = every([when, also]) if also else when
        parts = {"base": base, "what": what, "when": when, "rest": rest}
        return fetch(sql("{base} SELECT {what} FROM m " + each + " WHERE {when} {rest}", **parts))

    measures = [Measure.columns(db, query.aggregate, now)]
    if query.compare:
        before = in_days(*previous_bounds(query.period.kind, start, end))
        measures.append(Measure.columns(db, query.aggregate, before))
    counted = over(joined(", ", measures), when=Sql("1 = 1"))[0]
    total = Measure(query.aggregate, *counted[:3])
    page = sql("ORDER BY {order} LIMIT %s OFFSET %s", order=in_order(db, fields, query))
    offset = getattr(query, "offset", 0)  # Only a request to read has one.
    page.params += [query.limit, offset]
    ids = [row[0] for row in over(Sql("m.id"), rest=page)]
    result = {
        "rows": add_titles(actor, typ, loaded(actor, typ, ids, cloud), cloud),
        "total": total.rows,
        "truncated": total.rows > offset + query.limit,
        "value": total.value,
    }
    if query.period:
        result.update(
            period_start=start.isoformat() if start else None, period_end=end.isoformat() if end else None
        )
    if query.compare:
        result["previous_value"] = Measure(query.aggregate, *counted[3:]).value
    if query.group_by:
        field = fields[query.group_by.field]
        if query.group_by.bucket:
            result["groups"] = by_date(db, query, over, start, end)
        else:
            result["groups"] = by_value(db, query, over, field, names.get(field["key"], {}))
        # Keep the earlier wire shape readable by an already-open old client.
        if query.group_by.bucket == "day":
            result["series"] = [
                {"date": item["key"], "value": item["value"], "count": item["count"]}
                for item in result["groups"]
                if item["key"] != "null"
            ]
    return result


def loaded(actor, typ, ids, cloud=False):
    """These entries as this person may see them, in the given order."""
    from .kernel import resources, serialize

    found = resources(actor).in_bulk(ids)
    return [serialize(actor, found[pk], cloud, record_type=typ) for pk in ids]


def bar(key, label, measure):
    return {"key": key, "label": label, "value": measure.value, "count": measure.rows}


def by_date(db, query, over, start, end):
    from .kernel import fail

    size, nothing, buckets = query.group_by.bucket, Measure(query.aggregate), {}
    what = sql("m.g, {measure}", measure=Measure.columns(db, query.aggregate))
    for day, *measured in over(what, rest=Sql("GROUP BY m.g")):
        key = bucket_start(date.fromisoformat(day), size).isoformat() if day else "null"
        buckets[key] = buckets.get(key, nothing) + Measure(query.aggregate, *measured)
    actual = [date.fromisoformat(key) for key in buckets if key != "null"]
    lower = start or (min(actual) if actual else None)
    upper = end or (next_bucket(max(actual), size) if actual else None)
    if lower:
        day, filled = bucket_start(lower, size), 0
        while day < upper:
            filled += 1
            if filled > 4096:
                fail(
                    "query_budget",
                    "Date grouping exceeds 4,096 buckets; select a shorter period or larger bucket",
                    422,
                )
            buckets.setdefault(day.isoformat(), nothing)
            following = next_bucket(day, size)
            if following <= day:
                break
            day = following
    return [
        bar(key, "" if key == "null" else bucket_label(key, size), buckets[key]) for key in sorted(buckets)
    ]


def by_value(db, query, over, field, names):
    """The largest groups first. An entry counts once under each of its tags."""
    group, kind = query.group_by, field["kind"]
    measure, tags = Measure.columns(db, query.aggregate), kind == "tags"
    # Links are grouped by their own column, which already hides what this person may not see.
    column = Sql(f"m.v_{field['key']}")
    value = db.fold(Sql("x.value")) if tags else column
    label = Sql("min(x.value)") if tags else Sql("NULL")
    what = sql("{value} AS k, {label}, {measure}", value=value, label=label, measure=measure)
    each = sql(db.each, items=db.items(column)).text if tags else ""
    found = {}
    for raw, written, *measured in over(what, each=each, rest=Sql("GROUP BY 1")):
        if kind == "boolean" and raw is not None:
            raw = bool(raw)
        hidden = raw is None or raw == UNSEEN
        key = (raw or "null") if hidden else json.dumps(raw, ensure_ascii=False)
        name = "" if hidden else written if tags else names.get(raw, "") if kind in LINKED else str(raw)
        found[key] = (raw, name, Measure(query.aggregate, *measured))
    order = sorted(found, key=lambda key: (-Decimal(str(found[key][2].value or 0)), key))
    groups = [bar(key, found[key][1], found[key][2]) for key in order[: group.top]]
    folded = order[group.top :]
    if folded and group.others:
        other = Measure(query.aggregate)
        if tags:
            # An entry with several of the smaller tags still counts once.
            rest = [found[key][0] for key in folded]
            chosen = db.among(db.fold(Sql("x.value")), [tag for tag in rest if tag is not None])
            tests = [
                sql("EXISTS (SELECT 1 FROM {items} WHERE {tag})", items=db.items(column), tag=chosen),
                *([sql("{c} IS NULL", c=column)] if None in rest else []),
            ]
            other += Measure(query.aggregate, *over(measure, also=either(tests))[0])
        else:
            for key in folded:
                other += found[key][2]
        groups.append(bar("__other__", "Other", other))
    return groups


def entry_batches(actor, typ, size=500):
    """Every entry of a collection this person may see, a few hundred at a time."""
    from .references import add_titles

    entries = Entries(actor, typ.key)
    ids = [row[0] for row in fetch(sql("WITH {e} SELECT id FROM entries ORDER BY id", e=entries.step()))]
    for start in range(0, len(ids), size):
        yield add_titles(actor, typ, loaded(actor, typ, ids[start : start + size]))


def entries_with_text(actor, typ, text, limit):
    """Entries where any shown value this person may read contains the text, matching titles first."""
    from .kernel import field_visible
    from .references import add_titles, choices

    title = typ.body["title_field"]
    fields = [
        field
        for field in sorted(typ.body["fields"], key=lambda f: f["key"] != title)
        if field["kind"] in ("text", "choice", "tags", "link", "member", "record", "file")
        and not field.get("hidden")
        and (field.get("read") == "private" or field_visible(actor, field, None))
    ]
    entries, tests, part = Entries(actor, typ.key), [], text.casefold()
    db = entries.db

    def holds(column):
        return sql(db.contains, a=db.fold(column), b=db.fold(Sql("%s", text)))

    for field in fields:
        linked = field["kind"] in LINKED
        entries.field({**field, "kind": "text"} if linked else field)
        column = Sql(f"e.v_{field['key']}")
        if linked:
            named = choices(actor, field).items()
            test = db.among(column, [key for key, name in named if part in name.casefold()])
        elif field["kind"] == "tags":
            test = sql("EXISTS (SELECT 1 FROM {i} WHERE {t})", i=db.items(column), t=holds(Sql("x.value")))
        elif field["kind"] == "file":
            test = sql(
                f"EXISTS (SELECT 1 FROM {{i}} JOIN {TABLE} r ON r.key = x.value WHERE r.household_id = {{home}} "
                "AND r.kind = 'attachment' AND NOT r.archived AND {t})",
                i=db.items(column),
                home=home(actor),
                t=holds(Sql(db.top("filename"))),
            )
        else:
            test = holds(column)
        if field.get("read") == "private":
            test = sql("{t} AND e.owner_id = {me}", t=test, me=Sql("%s", actor.pk))
        tests.append(test)
    if not tests:
        return [], False
    first = joined(" ", [sql(f"WHEN {{t}} THEN {place}", t=test) for place, test in enumerate(tests)])
    found = fetch(
        sql(
            "WITH {e}, f AS (SELECT e.id, CASE {first} END AS place FROM entries e) "
            "SELECT id, place FROM f WHERE place IS NOT NULL "
            "ORDER BY CASE WHEN place = 0 THEN 0 ELSE 1 END, id LIMIT {limit}",
            e=entries.step(),
            first=first,
            limit=Sql("%s", limit + 1),
        )
    )[: limit + 1]
    rows = add_titles(actor, typ, loaded(actor, typ, [pk for pk, _ in found[:limit]]))
    matched = [fields[place]["key"] for _, place in found[:limit]]
    return list(zip(matched, rows, strict=True)), len(found) > limit
