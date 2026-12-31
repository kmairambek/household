"""The first reader: every rule in plain Python over entries in memory. The SQL reader must agree with it."""

import json
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Q
from django.utils import timezone

from household.queries import (
    bucket_label,
    bucket_start,
    next_bucket,
    period_bounds,
    previous_bounds,
    query_fields,
    validate_query,
)


def visible_entries(actor, type_key):
    from household.kernel import adult, resources

    visibility = Q(body__visibility="household") | Q(owner=actor, body__visibility="private")
    if adult(actor):
        visibility |= Q(body__visibility="adults")
    found = list(
        resources(actor)
        .filter(kind="record", archived=False, body__type_key=type_key)
        .filter(visibility)
        .order_by("id")
    )
    return found


def query_rows(actor, query, cloud=False):
    from household.kernel import fail, field_visible, readable, serialize
    from household.query_sql import UNSEEN
    from household.references import add_titles, choices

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
            [
                serialize(actor, row, cloud, record_type=typ)
                for row in matched[getattr(query, "offset", 0) : getattr(query, "offset", 0) + query.limit]
            ],
            cloud,
        ),
        "total": len(matched),
        "truncated": len(matched) > getattr(query, "offset", 0) + query.limit,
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
