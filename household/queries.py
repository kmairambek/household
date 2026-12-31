"""Bounded, viewer-authorized dashboard query interpreter (grammar 1.1)."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Q
from django.utils import timezone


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


def visible_entries(actor, type_key):
    from .kernel import adult, fail, resources

    visibility = Q(body__visibility="household") | Q(owner=actor, body__visibility="private")
    if adult(actor):
        visibility |= Q(body__visibility="adults")
    found = list(
        resources(actor)
        .filter(kind="record", archived=False, body__type_key=type_key)
        .filter(visibility)
        .order_by("id")[:2001]
    )
    if len(found) > 2000:
        fail("query_budget", "This type exceeds the v1 query budget of 2,000 visible records", 422)
    return found


def entries_with_text(actor, typ, text, limit):
    """Entries where any shown value this person may read contains the text, matching titles first."""
    from .attachments import file_names
    from .kernel import field_visible, serialize
    from .references import add_titles, choices

    wanted, title = text.casefold(), typ.body["title_field"]
    fields = [
        field
        for field in sorted(typ.body["fields"], key=lambda f: f["key"] != title)
        if field["kind"] in ("text", "choice", "tags", "link", "member", "record", "file")
        and not field.get("hidden")
    ]
    names = {f["key"]: choices(actor, f) for f in fields if f["kind"] in ("member", "record")}

    rows = visible_entries(actor, typ.key)
    files = file_names(actor, fields, rows)

    def written(field, value):
        if field["key"] in names:
            return names[field["key"]].get(value, "")
        if field["kind"] == "file":
            value = [files.get(key, "") for key in value]
        return "\n".join(value) if isinstance(value, list) else value

    found = []
    for row in rows:
        for field in fields:
            value = row.body["data"].get(field["key"])
            if value is None or not field_visible(actor, field, row.owner_id):
                continue
            if wanted in written(field, value).casefold():
                found.append((field["key"], row))
                break
    found.sort(key=lambda item: item[0] != title)
    shown = [serialize(actor, row, record_type=typ) for _, row in found[:limit]]
    matched = [key for key, _ in found[:limit]]
    return list(zip(matched, add_titles(actor, typ, shown), strict=True)), len(found) > limit


def query_rows(actor, query, cloud=False):
    from .kernel import fail, field_visible, readable, serialize
    from .references import UNSEEN, add_titles, choices

    typ = validate_query(actor, query)
    if not readable(actor, typ, cloud):
        fail("forbidden", "This type cannot be disclosed to the provider", 403)
    fields = {field["key"]: field for field in typ.body["fields"]}
    if any(not field_visible(actor, fields[key], typ.owner_id, cloud) for key in query_fields(query)):
        fail("forbidden", "Query references a sealed field", 403)
    candidates = visible_entries(actor, query.type_key)
    zone = ZoneInfo(actor.household.timezone)
    # What this person calls the people and entries this query compares, sorts or groups by.
    names = {
        key: choices(actor, fields[key], cloud)
        for key in query_fields(query)
        if fields[key]["kind"] in ("record", "member")
    }

    def value_of(row, key):
        value = row.body["data"].get(key)
        unseen = fields[key]["kind"] == "record" and value is not None and value not in names[key]
        return UNSEEN if unseen else value

    def day_value(row, key):
        value = row.body["data"].get(key)
        if value in (None, ""):
            return None
        return (
            datetime.fromisoformat(value).astimezone(zone).date()
            if fields[key]["kind"] == "datetime"
            else date.fromisoformat(value)
        )

    def normalized(key, value):
        if value is None:
            return None
        if fields[key]["kind"] == "datetime":
            return datetime.fromisoformat(value)
        return Decimal(str(value)) if fields[key]["kind"] in ("money", "number") else value

    def sortable(key, value):
        kind = fields[key]["kind"]
        if kind in ("record", "member"):
            return names[key].get(value, "").casefold(), value
        return [tag.casefold() for tag in value] if kind == "tags" else normalized(key, value)

    def matches(row):
        for pred in query.where:
            kind = fields[pred.field]["kind"]
            raw = value_of(row, pred.field)
            a = normalized(pred.field, raw)
            if pred.op == "is_empty":
                ok = (raw in (None, "")) == (pred.value is not False)
            elif kind == "tags":
                wanted = pred.value if pred.op == "in" else [pred.value]
                found = {tag.casefold() for tag in raw or [None] if tag} or {None}
                ok = any((w.strip().casefold() if w else None) in found for w in wanted) != (pred.op == "ne")
            elif kind == "record" and pred.op == "contains":
                ok = pred.value.casefold() in names[pred.field].get(raw, "").casefold()
            elif pred.op == "in":
                ok = a in [normalized(pred.field, value) for value in pred.value]
            else:
                b = normalized(pred.field, pred.value)
                if pred.op == "eq":
                    ok = a == b
                elif pred.op == "ne":
                    ok = a != b
                elif a is None or b is None:
                    ok = False
                elif pred.op == "contains":
                    ok = b.casefold() in a.casefold()
                else:
                    ok = {
                        "lt": lambda: a < b,
                        "lte": lambda: a <= b,
                        "gt": lambda: a > b,
                        "gte": lambda: a >= b,
                    }[pred.op]()
            if not ok:
                return False
        return True

    filtered = [row for row in candidates if matches(row)]
    start, end = (
        period_bounds(query.period.kind, timezone.localdate(timezone=zone)) if query.period else (None, None)
    )

    def in_period(row, lower, upper):
        if lower is None:
            return True
        day = day_value(row, query.period.field)
        return day is not None and lower <= day < upper

    matched = [row for row in filtered if in_period(row, start, end)]
    if query.order_by:
        key = query.order_by
        # Missing values always go last, in either direction.
        present = [row for row in matched if row.body["data"].get(key) is not None]
        present.sort(key=lambda row: sortable(key, value_of(row, key)), reverse=query.descending)
        matched = present + [row for row in matched if row.body["data"].get(key) is None]

    def aggregate(rows):
        if query.aggregate == "count":
            return len(rows)
        if query.aggregate is None:
            return None
        values = [
            Decimal(str(row.body["data"][query.aggregate_field]))
            for row in rows
            if row.body["data"].get(query.aggregate_field) is not None
        ]
        if query.aggregate == "sum":
            return str(sum(values, Decimal(0)))
        if not values:
            return None
        if query.aggregate == "avg":
            return str(sum(values, Decimal(0)) / len(values))
        return str((min if query.aggregate == "min" else max)(values))

    result = {
        "rows": add_titles(
            actor,
            typ,
            [serialize(actor, row, cloud, record_type=typ) for row in matched[: query.limit]],
            cloud,
        ),
        "total": len(matched),
        "truncated": len(matched) > query.limit,
        "value": aggregate(matched),
    }
    if query.period:
        result.update(
            period_start=start.isoformat() if start else None, period_end=end.isoformat() if end else None
        )
    if query.compare:
        previous_start, previous_end = previous_bounds(query.period.kind, start, end)
        result["previous_value"] = aggregate(
            [row for row in filtered if in_period(row, previous_start, previous_end)]
        )
    if query.group_by:
        group = query.group_by
        buckets, labels = {}, {}
        kind = fields[group.field]["kind"]
        for row in matched:
            raw = value_of(row, group.field)
            if group.bucket:
                day = day_value(row, group.field)
                key = bucket_start(day, group.bucket).isoformat() if day else "null"
                found = {key: bucket_label(key, group.bucket) if day else ""}
            elif raw is None or raw == UNSEEN:
                found = {raw or "null": ""}
            elif kind == "tags":
                # An entry counts once under each of its tags.
                found = {json.dumps(tag.casefold(), ensure_ascii=False): tag for tag in raw}
            else:
                named = names[group.field].get(raw, "") if kind in ("member", "record") else str(raw)
                found = {json.dumps(raw, ensure_ascii=False): named}
            for key, label in found.items():
                buckets.setdefault(key, []).append(row)
                labels.setdefault(key, label)
        if group.bucket:
            actual = [date.fromisoformat(key) for key in buckets if key != "null"]
            lower = start or (min(actual) if actual else None)
            upper = end or (next_bucket(max(actual), group.bucket) if actual else None)
            if lower:
                day = bucket_start(lower, group.bucket)
                filled = 0
                while day < upper:
                    filled += 1
                    if filled > 4096:
                        fail(
                            "query_budget",
                            "Date grouping exceeds 4,096 buckets; select a shorter period or larger bucket",
                            422,
                        )
                    key = day.isoformat()
                    buckets.setdefault(key, [])
                    labels[key] = bucket_label(key, group.bucket)
                    following = next_bucket(day, group.bucket)
                    if following <= day:
                        break
                    day = following
            ordered = sorted(buckets)
        else:
            ordered = sorted(buckets, key=lambda key: (-(Decimal(str(aggregate(buckets[key]) or 0))), key))
        groups = [
            {"key": key, "label": labels[key], "value": aggregate(buckets[key]), "count": len(buckets[key])}
            for key in ordered
        ]
        if not group.bucket and len(groups) > group.top:
            folded = list({row.pk: row for key in ordered[group.top :] for row in buckets[key]}.values())
            groups = groups[: group.top]
            if group.others:
                groups.append(
                    {"key": "__other__", "label": "Other", "value": aggregate(folded), "count": len(folded)}
                )
        result["groups"] = groups
        # Keep the earlier wire shape readable by an already-open old client.
        if group.bucket == "day":
            result["series"] = [
                {"date": item["key"], "value": item["value"], "count": item["count"]}
                for item in groups
                if item["key"] != "null"
            ]
    return result
