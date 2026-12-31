"""Compact model drafts compiled into the same contracts used by the page editor."""

import copy
import hashlib
from typing import Annotated, Literal

from pydantic import Field, model_validator

from household_sdk.contracts import (
    NAMELESS,
    Aggregate,
    Bucket,
    Chart,
    Component,
    Contract,
    FieldDef,
    GroupBy,
    Key,
    Label,
    PageDef,
    Period,
    PeriodKind,
    Policy,
    Predicate,
    Query,
    TypeDef,
)


def scoped_key(*parts):
    key = "_".join(parts)
    return key if len(key) <= 64 else key[:51] + "_" + hashlib.sha256(key.encode()).hexdigest()[:12]


def free_key(key, occupied):
    """A key nothing uses, counting removed items that can still come back."""
    candidate, number = key, 2
    while candidate in occupied:
        candidate = scoped_key(key, str(number))
        number += 1
    return candidate


class DraftField(FieldDef):
    @model_validator(mode="before")
    @classmethod
    def only_what_applies(cls, value):
        """Small models fill in settings of other kinds. Those mean nothing, so they are left out."""
        if not isinstance(value, dict):
            return value
        belongs = {
            "options": "choice",
            "type_key": "record",
            "min": "number",
            "max": "number",
            "accept": "file",
        }
        return {k: v for k, v in value.items() if k not in belongs or value.get("kind") == belongs[k]}


def with_own_title(value):
    """Name entries by a field that can name them, when a model chose a person, a link or tags."""
    if not isinstance(value, dict) or not isinstance(value.get("fields"), list):
        return value
    kinds = {f.get("key"): f.get("kind") for f in value["fields"] if isinstance(f, dict)}
    title = value.get("title_field") or next(iter(kinds), None)
    able = [key for key, kind in kinds.items() if kind not in NAMELESS]
    if kinds.get(title) in NAMELESS and able:
        title = next((key for key in able if kinds[key] == "text"), able[0])
    return {**value, "title_field": title}


def link_fields(fields, known):
    """Point linked fields at collections that exist. A name for one that does not is kept as text."""
    result = []
    for field in fields:
        data = field.model_dump()
        if data["kind"] == "record":
            data["type_key"] = known.get(data["type_key"])
            if data["type_key"] is None:
                data["kind"] = "text"
        result.append(FieldDef.model_validate(data))
    return result


class NewType(Contract):
    key: Key
    label: Label
    plural: Label
    fields: list[DraftField] = Field(min_length=1, max_length=16)
    title_field: Key | None = None

    _title = model_validator(mode="before")(with_own_title)


class DraftBlock(Contract):
    title: Label
    kind: Literal["metric", "chart", "table", "list", "cards", "gallery", "form", "agenda", "text"] = Field(
        description="metric: one number; chart: grouped series or progress toward a goal; list/table/cards: records; gallery: their photos and videos; form: data entry; agenda: calendar; text: note"
    )
    key: Key | None = Field(
        default=None, description="Existing block key when editing one block; omit for a new block"
    )
    type_key: Key | None = None
    chart_type: Literal["bar", "line", "area", "donut", "progress"] | None = Field(
        default=None,
        description="Chart mark, otherwise null. progress ONLY for a numeric target; donut for category shares; line/area for trends; bar for grouped values.",
    )
    target: Annotated[str, Field(pattern=r"^\d+(\.\d+)?$")] | float | None = Field(
        default=None, description="Numeric goal only for progress; null for other blocks"
    )
    period: PeriodKind | None = Field(
        default=None,
        description="last_month is the previous calendar month, not last_30_days. Relative dates use this field, never invented absolute date filters.",
    )
    date_field: Key | None = Field(
        default=None, description="Date field override; otherwise the collection's first date field"
    )
    aggregate: Aggregate | None = Field(
        default=None,
        description="count = row count; sum = total; avg = arithmetic mean; min = minimum; max = maximum. Honour the requested calculation.",
    )
    aggregate_field: Key | None = Field(
        default=None, description="Numeric field; otherwise the first money/number field"
    )
    group_by: Key | None = Field(
        default=None, description="Field key to group an aggregate by; null for ungrouped metrics and lists"
    )
    bucket: Bucket | None = Field(
        default=None, description="Only for a date/datetime group_by field; null for categorical groups"
    )
    top: int = Field(
        default=12,
        ge=1,
        le=31,
        description="Number of largest groups requested, e.g. top 2 means 2; otherwise 12",
    )
    others: bool = True
    compare: bool = False
    filters: list[Predicate] = Field(
        default_factory=list,
        max_length=4,
        description="Additional conditions explicitly requested by the user. Usually empty [] when period already selects dates. Never add example conditions or invented dates.",
    )
    fields: list[Key] = Field(
        default_factory=list,
        max_length=12,
        description="Visible field keys. A list already shows the title: choose at most two additional fields.",
    )
    order_by: Key | None = None
    descending: bool = True
    limit: int = Field(default=10, ge=1, le=50)
    span: Literal["full", "half", "third"] = "full"
    rail: Key | None = Field(
        default=None,
        description="Null unless a swipeable strip was requested. Give two related blocks exactly the SAME group name, not separate names.",
    )
    text: str = Field(default="", max_length=1000)
    date_mode: Literal["date", "yearly"] = "date"


class PageDraft(Contract):
    summary: str = Field(min_length=1, max_length=240, description="Short audit title")
    reply: str = Field(default="", max_length=3500, description="Complete concise answer to the user")
    page_key: Key = Field(description="Use home for the homepage, otherwise a custom page key")
    title: Label
    description: str | None = Field(default=None, max_length=240)
    order: int | None = Field(default=None, ge=0, le=100)
    new_types: list[NewType] = Field(
        default_factory=list,
        max_length=3,
        description="Declare every NEW collection/entity requested, even if no block uses it yet. Reuse existing types without redeclaring. Empty only when none was requested.",
    )
    blocks: list[DraftBlock] = Field(default_factory=list, max_length=12)
    keep_existing_blocks: bool = True
    limitation: str = Field(
        default="",
        max_length=1000,
        description="Explain any requested feature that cannot be represented; otherwise empty",
    )

    @model_validator(mode="after")
    def unique_block_keys(self):
        keys = [b.key for b in self.blocks if b.key]
        if len(keys) != len(set(keys)):
            raise ValueError("Draft block keys must be unique")
        return self

    def to_plan(self, context, occupied=()):
        types = {r["key"]: copy.deepcopy(r["body"]) for r in context["resources"] if r["kind"] == "type"}
        old = next(
            (r["body"] for r in context["resources"] if r["kind"] == "page" and r["key"] == self.page_key),
            None,
        )
        policy = Policy.model_validate(old["policy"]) if old else Policy(read="adults", write="adults")
        operations, renamed = [], {}
        # A collection comes after the ones its fields point to.
        waiting, ordered = list(self.new_types), []
        while waiting:
            others = {typ.key for typ in waiting}
            ready = [t for t in waiting if not {f.type_key for f in t.fields} & (others - {t.key})]
            ordered += ready or waiting
            waiting = [t for t in waiting if ready and t not in ready]
        for typ in ordered:
            if typ.key in types:
                raise ValueError(f"Type {typ.key} already exists; reuse it rather than redeclaring it")
            type_key = renamed[typ.key] = free_key(typ.key, occupied)
            definition = TypeDef(
                label=typ.label,
                plural=typ.plural,
                title_field=typ.title_field or typ.fields[0].key,
                fields=link_fields(typ.fields, {**{key: key for key in types}, **renamed}),
                policy=policy,
            )
            types[type_key] = definition.model_dump()
            operations.append(
                {"op": "schema.put_type", "key": type_key, "definition": definition.model_dump()}
            )
        components = copy.deepcopy(old["components"]) if old and self.keep_existing_blocks else []
        occupied_queries = {r["key"] for r in context["resources"] if r["kind"] == "query"}
        for index, block in enumerate(self.blocks, 1):
            if block.type_key in renamed:
                block = block.model_copy(update={"type_key": renamed[block.type_key]})
            fields = {f["key"]: f for f in types.get(block.type_key, {}).get("fields", [])}
            # Some constrained local decoders spell an absent reference as the
            # string "null". Only normalise it when no such real field exists.
            absent = {
                name: None
                for name in ("group_by", "date_field", "aggregate_field", "order_by")
                if getattr(block, name) == "null" and "null" not in fields
            }
            if absent:
                block = block.model_copy(update=absent)
            if block.kind != "text" and not fields:
                raise ValueError(
                    f"Unknown collection {block.type_key}; choose an existing type key or declare it in new_types"
                )
            # These explicit data encodings imply their visual form. Keep a small
            # model's grouping/target intent even if it calls the block a metric.
            if block.kind == "metric" and (block.group_by or block.target is not None):
                block = block.model_copy(
                    update={
                        "kind": "chart",
                        "chart_type": "progress"
                        if block.target is not None
                        else block.chart_type
                        if block.chart_type not in (None, "progress")
                        else "bar",
                    }
                )
            existing = next((c for c in components if block.key and c["key"] == block.key), None)
            key = block.key or f"block_{index}"
            suffix = index
            while not block.key and any(c["key"] == key for c in components):
                suffix += 1
                key = f"block_{suffix}"
            component = {
                "key": key,
                "kind": block.kind,
                "title": block.title,
                "type_key": block.type_key,
                "fields": block.fields,
                "span": block.span,
                "rail": block.rail,
                "text": block.text,
                "date_mode": block.date_mode,
                "compare": block.compare and block.kind == "metric",
            }
            date_field = block.date_field or next(
                (k for k, f in fields.items() if f["kind"] in ("date", "datetime")), None
            )
            numeric = (
                block.aggregate_field
                or next((k for k, f in fields.items() if f["kind"] == "money"), None)
                or next((k for k, f in fields.items() if f["kind"] == "number"), None)
            )
            if block.kind == "list":
                component["fields"] = [
                    key for key in block.fields if key != types[block.type_key]["title_field"]
                ]
            if block.kind == "agenda" and not block.fields:
                if not date_field:
                    raise ValueError("An agenda requires a date field")
                component["fields"] = [date_field]
            if block.kind not in ("form", "text"):
                aggregate = block.aggregate
                if block.kind in ("metric", "chart") and not aggregate:
                    aggregate = "sum" if numeric else "count"
                period = Period(kind=block.period, field=date_field) if block.period and date_field else None
                if block.period and not date_field:
                    raise ValueError("This period needs a date field in the collection")
                grouping = block.group_by
                bucket = block.bucket
                chart_type = block.chart_type or "bar"
                if block.kind == "chart" and chart_type != "progress" and not grouping:
                    grouping = date_field
                    if not grouping:
                        grouping = next(
                            (
                                k
                                for k, f in fields.items()
                                if f["kind"] in ("choice", "boolean", "text", "tags", "member", "record")
                                and k != types[block.type_key]["title_field"]
                            ),
                            None,
                        )
                    if not grouping:
                        raise ValueError("Choose a grouping field for the chart")
                if grouping and fields.get(grouping, {}).get("kind") in ("date", "datetime") and not bucket:
                    bucket = "month" if block.period in ("this_year", "last_12_months", "all_time") else "day"
                if grouping and fields.get(grouping, {}).get("kind") not in ("date", "datetime"):
                    bucket = None  # Time granularity does not apply to a categorical group.
                if block.kind == "chart":
                    component["chart"] = Chart(
                        type=chart_type, target=block.target if chart_type == "progress" else None
                    ).model_dump()
                query = Query(
                    type_key=block.type_key,
                    where=block.filters,
                    period=period,
                    aggregate=aggregate,
                    aggregate_field=numeric if aggregate in ("sum", "avg", "min", "max") else None,
                    group_by=GroupBy(field=grouping, bucket=bucket, top=block.top, others=block.others)
                    if grouping
                    else None,
                    compare="previous_period" if block.compare else None,
                    order_by=block.order_by
                    or (date_field if block.kind in ("list", "table", "cards", "gallery") else None),
                    descending=block.descending,
                    limit=block.limit,
                )
                used = (
                    {p.field for p in query.where}
                    | set(block.fields)
                    | {
                        k
                        for k in (
                            date_field if period else None,
                            query.aggregate_field,
                            grouping,
                            query.order_by,
                        )
                        if k
                    }
                )
                if used - fields.keys():
                    raise ValueError("Unknown fields: " + ", ".join(sorted(used - fields.keys())))
                query_key = existing.get("query_key") if existing else None
                if query_key and not query_key.startswith(scoped_key("q", self.page_key) + "_"):
                    query_key = None  # Copy shared source queries rather than changing another page.
                if not query_key:
                    suffix = index
                    query_key = scoped_key("q", self.page_key, str(suffix))
                    while query_key in occupied_queries:
                        suffix += 1
                        query_key = scoped_key("q", self.page_key, str(suffix))
                occupied_queries.add(query_key)
                component["query_key"] = query_key
                operations.append({"op": "query.save", "key": query_key, "definition": query.model_dump()})
            # Validation is shared with hand-authored SDK and editor operations.
            compiled = Component.model_validate(component).model_dump()
            if existing:
                components[components.index(existing)] = compiled
            else:
                components.append(compiled)
        if not self.blocks and not self.new_types and (self.limitation or not old):
            return {
                "summary": self.summary,
                "reply": self.reply,
                "limitation": self.limitation,
                "operations": [],
            }
        # A draft may label just one chart as swipeable, or name its partner
        # differently. Resolve that layout hint without adding data or queries.
        # Strict SDK pages still require a rail with at least two members.
        for c in components:
            if not c.get("rail") or sum(b.get("rail") == c["rail"] for b in components) != 1:
                continue
            partner = next(
                (
                    b
                    for b in components
                    if b is not c
                    and c["kind"] in ("chart", "metric")
                    and b["kind"] in ("chart", "metric")
                    and b.get("type_key") == c.get("type_key")
                    and (not b.get("rail") or sum(x.get("rail") == b["rail"] for x in components) == 1)
                ),
                None,
            )
            if partner:
                partner["rail"] = c["rail"]
            else:
                c["rail"] = None
        page = PageDef(
            title=self.title,
            description=self.description
            if self.description is not None
            else old.get("description", "")
            if old
            else "",
            order=self.order if self.order is not None else old.get("order", 0) if old else 0,
            icon=old.get("icon") if old else None,
            components=components,
            policy=policy,
        )
        operations.append({"op": "ui.put_page", "key": self.page_key, "definition": page.model_dump()})
        return {
            "summary": self.summary,
            "reply": self.reply,
            "limitation": self.limitation,
            "operations": operations,
        }


def compact_context(context):
    """Only permitted keys/labels/field kinds; full bodies stay in the trusted compiler."""
    return {
        "household": context["household"],
        "current_page_key": context.get("current_page_key"),
        "types": [
            {
                "key": r["key"],
                "label": r["body"]["label"],
                "fields": [
                    {
                        **{k: f[k] for k in ("key", "label", "kind", "options", "required") if k in f},
                        **{k: f[k] for k in ("type_key", "min", "max") if f.get(k) is not None},
                    }
                    for f in r["body"]["fields"]
                ],
            }
            for r in context["resources"]
            if r["kind"] == "type"
        ],
        "current_blocks": [
            {k: c.get(k) for k in ("key", "title", "kind", "type_key", "rail")}
            for r in context["resources"]
            if r["kind"] == "page" and r["key"] == context.get("current_page_key")
            for c in r["body"]["components"]
        ],
        "pages": [
            {"key": r["key"], "title": r["body"]["title"]}
            for r in context["resources"]
            if r["kind"] == "page"
        ],
    }
