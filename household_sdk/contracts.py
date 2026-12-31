from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Label = Annotated[str, Field(min_length=1, max_length=100)]
Scalar = str | int | float | bool | None
Number = int | float
# What one field of an entry holds. Only `tags` holds several words.
Value = Scalar | Annotated[list[str], Field(max_length=20)]

# Drawings bundled with the interface. A name is data, like a label; the screens fall back to a table.
ICONS = (
    "table home users heart book film music camera image files wallet piggy-bank shopping-cart package "
    "utensils car plane map-pin calendar clock bell check-square list star gift cake leaf paw-print baby "
    "graduation-cap dumbbell pill hammer key phone briefcase chart lightbulb"
).split()


def known_icon(value):
    if value not in ICONS:
        raise ValueError("Choose an icon from: " + ", ".join(ICONS))
    return value


Icon = Annotated[str, Field(max_length=40), AfterValidator(known_icon)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Policy(Contract):
    read: Literal["household", "adults", "private"] = "household"
    write: Literal["household", "adults", "private"] = "adults"
    sealed: bool = False


# These say nothing on their own, so they cannot name an entry.
NAMELESS = ("member", "record", "tags", "file")


class FieldDef(Contract):
    key: Key
    label: Label
    kind: Literal[
        "text",
        "number",
        "money",
        "date",
        "datetime",
        "boolean",
        "choice",
        "tags",
        "link",
        "member",
        "record",
        "file",
    ] = Field(
        description="number: counts, weights, temperatures, durations, scores. money: only prices and payments. choice: one of a fixed list in options. tags: several short words. link: a web address. member: someone with their own account in this household; use text for a child, pet or anybody else. record: an entry of the collection in type_key. file: photos, videos, sound recordings, scans or PDFs that people upload"
    )
    required: bool = False
    options: list[Label] = Field(default_factory=list, max_length=30)
    type_key: Key | None = Field(
        default=None, description="Only for kind record: the collection to choose from"
    )
    accept: list[Literal["image", "video", "audio", "pdf", "text"]] = Field(
        default_factory=list,
        max_length=5,
        description="Only for kind file: what may be added. Empty: anything",
    )
    min: Number | None = Field(
        default=None, ge=-1e15, le=1e15, description="Only for kind number: lowest value"
    )
    max: Number | None = Field(
        default=None, ge=-1e15, le=1e15, description="Only for kind number: highest value"
    )
    read: Literal["household", "adults", "private"] = "household"
    sealed: bool = False
    hidden: bool = Field(
        default=False, description="Keep saved values but stop showing and asking for this field"
    )

    @model_validator(mode="after")
    def valid_choices(self):
        if self.kind == "choice" and (not self.options or len(set(self.options)) != len(self.options)):
            raise ValueError("Choice fields require unique options")
        if self.kind != "choice" and self.options:
            raise ValueError("Only choice fields accept options")
        if (self.kind == "record") != (self.type_key is not None):
            raise ValueError("Record fields, and only they, need type_key: the collection to choose from")
        if self.accept and (self.kind != "file" or len(set(self.accept)) != len(self.accept)):
            raise ValueError("Only file fields accept a list of kinds of files, each once")
        if self.kind != "number" and (self.min is not None or self.max is not None):
            raise ValueError("Only number fields accept min and max")
        if self.min is not None and self.max is not None and self.min >= self.max:
            raise ValueError("min must be lower than max")
        if self.hidden and self.required:
            raise ValueError("A hidden field cannot be required")
        return self


class TypeDef(Contract):
    label: Label
    plural: Label
    title_field: Key
    fields: list[FieldDef] = Field(min_length=1, max_length=32)
    policy: Policy = Field(default_factory=Policy)

    @model_validator(mode="after")
    def unique_fields(self):
        keys = [f.key for f in self.fields]
        if len(set(keys)) != len(keys) or self.title_field not in keys:
            raise ValueError("Fields must be unique and include title_field")
        title = next(f for f in self.fields if f.key == self.title_field)
        if title.hidden:
            raise ValueError("The title field cannot be hidden")
        if title.kind in NAMELESS:
            raise ValueError("The title field needs a value of its own, such as text")
        return self


class Predicate(Contract):
    field: Key
    op: Literal["eq", "ne", "lt", "lte", "gt", "gte", "contains", "in", "is_empty"]
    value: Scalar | list[Scalar] = None

    @model_validator(mode="after")
    def valid_operand(self):
        if self.op == "in":
            if not isinstance(self.value, list) or not 1 <= len(self.value) <= 20:
                raise ValueError("in requires between one and twenty values")
        elif isinstance(self.value, list):
            raise ValueError("Only in accepts a list")
        if self.op == "is_empty" and self.value is not None and not isinstance(self.value, bool):
            raise ValueError("is_empty accepts true, false, or null (true)")
        return self


PeriodKind = Literal[
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "this_year",
    "last_12_months",
    "all_time",
]
Aggregate = Literal["count", "sum", "avg", "min", "max"]
Bucket = Literal["day", "week", "month", "year"]


class Period(Contract):
    kind: PeriodKind
    field: Key


class GroupBy(Contract):
    field: Key
    bucket: Bucket | None = None
    top: int = Field(default=12, ge=1, le=31)
    others: bool = True


class Query(Contract):
    type_key: Key
    where: list[Predicate] = Field(default_factory=list, max_length=8)
    order_by: Key | None = None
    descending: bool = False
    limit: int = Field(default=100, ge=1, le=200)
    aggregate: Aggregate | None = None
    aggregate_field: Key | None = None
    period: Period | None = None
    group_by: GroupBy | None = None
    compare: Literal["previous_period"] | None = None

    @model_validator(mode="before")
    @classmethod
    def legacy_query(cls, value):
        if not isinstance(value, dict):
            return value
        data = dict(value)
        date_field = data.pop("date_field", None)
        daily = data.pop("group_by_day", False)
        if data.get("period") == "current_month":
            if not date_field:
                raise ValueError("Legacy current_month needs date_field")
            data["period"] = {"kind": "this_month", "field": date_field}
        elif date_field:
            raise ValueError("date_field is only accepted with legacy current_month")
        if daily:
            if not date_field or "group_by" in data:
                raise ValueError("Invalid legacy daily grouping")
            data["group_by"] = {"field": date_field, "bucket": "day"}
        return data

    @model_validator(mode="after")
    def valid_period(self):
        if self.group_by and not self.aggregate:
            raise ValueError("Grouping requires an aggregate")
        if self.compare and (not self.period or self.period.kind == "all_time" or not self.aggregate):
            raise ValueError("Comparison requires a bounded period and aggregate")
        return self


class ReadQuery(Query):
    """A query as someone reads it. How far they have paged is never saved with a block."""

    offset: int = Field(default=0, ge=0, le=1_000_000, description="Entries to skip, for the next page")


class Chart(Contract):
    type: Literal["bar", "line", "area", "donut", "progress"]
    target: Scalar = None
    show_values: bool = True

    @model_validator(mode="after")
    def valid_target(self):
        if self.type == "progress":
            from decimal import Decimal, InvalidOperation

            try:
                if isinstance(self.target, bool) or self.target is None:
                    raise ValueError("Progress requires a positive numeric target")
                target = Decimal(str(self.target))
                if not target.is_finite() or target <= 0 or target > Decimal("1e15"):
                    raise ValueError("Progress requires a positive finite target")
            except InvalidOperation:
                raise ValueError("Progress requires a numeric target") from None
        elif self.target is not None:
            raise ValueError("Only progress accepts a target")
        return self


class Component(Contract):
    key: Key
    kind: Literal[
        "table", "cards", "form", "metric", "text", "agenda", "chart", "list", "gallery", "daily_totals"
    ]
    title: Label
    type_key: Key | None = None
    query_key: Key | None = None
    fields: list[Key] = Field(default_factory=list, max_length=12)
    text: str = Field(default="", max_length=1000)
    span: Literal["full", "half", "third"] = "full"
    date_mode: Literal["date", "yearly"] = "date"
    rail: Key | None = None
    chart: Chart | None = None
    compare: bool = False

    @model_validator(mode="after")
    def binding(self):
        if (self.kind == "chart") != (self.chart is not None):
            raise ValueError("Chart configuration is required only for chart components")
        if self.kind == "chart" and not self.query_key:
            raise ValueError("Charts require a saved query")
        if self.compare and self.kind != "metric":
            raise ValueError("Only metrics can display comparison deltas")
        if self.kind == "list" and len(self.fields) > 2:
            raise ValueError("Lists display the title plus at most two fields")
        if self.kind == "daily_totals" and not self.query_key:
            raise ValueError("Daily totals need a saved daily sum query")
        if self.date_mode != "date" and self.kind != "agenda":
            raise ValueError("Only agenda components accept yearly date mode")
        if self.kind == "agenda" and not self.fields:
            raise ValueError("Agenda components need a date field first")
        if self.kind == "text":
            if self.type_key or self.query_key or self.fields:
                raise ValueError("Text components cannot bind records")
        elif self.kind == "form":
            if not self.type_key or self.query_key:
                raise ValueError("Forms require type_key and cannot bind queries")
        elif not self.type_key and not self.query_key:
            raise ValueError("Data components require a type or saved query")
        return self


class PageDef(Contract):
    title: Label
    description: str = Field(default="", max_length=240)
    order: int = Field(default=0, ge=0, le=100)
    icon: Icon | None = None
    components: list[Component] = Field(default_factory=list, max_length=20)
    policy: Policy = Field(default_factory=Policy)

    @model_validator(mode="after")
    def unique_components(self):
        if len({c.key for c in self.components}) != len(self.components):
            raise ValueError("Component keys must be unique")
        rails = [c.rail for c in self.components if c.rail]
        if any(rails.count(rail) < 2 for rail in set(rails)):
            raise ValueError("A rail must contain at least two components")
        return self


class Repeat(Contract):
    """How often a reminder comes back, counted from a date in the entry."""

    count: int = Field(default=1, ge=1, le=366)
    unit: Literal["hour", "day", "week", "month", "year"]
    # When in the day, on the household's clock. Without it a date counts from the start of the day.
    time: str | None = Field(default=None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    # The date says when it was done last, or when it is due next.
    date_means: Literal["last", "next"] = "last"
    # Every entry repeats on its own, or only the newest one counts, as in a diary.
    entries: Literal["each", "newest"] = "each"
    # A date in the entry after which it no longer repeats.
    until_field: Key | None = None

    @property
    def shortest_days(self):
        return self.count * {"hour": 0, "day": 1, "week": 7, "month": 28, "year": 365}[self.unit]

    @model_validator(mode="after")
    def valid_repeat(self):
        if self.unit == "hour" and self.time:
            raise ValueError("A reminder that repeats by the hour counts from the time in the entry")
        if self.entries == "newest" and (self.date_means != "last" or self.until_field):
            raise ValueError("Only reminders for each entry can have a next date or an end")
        return self


class WorkflowDef(Contract):
    label: Label
    type_key: Key
    date_field: Key | None = None
    days_before: int = Field(default=30, ge=0, le=365)
    schedule: Literal["date", "relative", "weekly", "yearly", "every"] = "date"
    every: Repeat | None = None
    offset_days: int = Field(default=0, ge=-365, le=365)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    recipients: Literal["self", "adults", "household"] = "self"
    enabled: bool = True

    @model_validator(mode="after")
    def valid_schedule(self):
        if (self.schedule == "every") != bool(self.every):
            raise ValueError("Repeating reminders, and only those, need every with a count and a unit")
        if self.schedule == "every":
            if "days_before" not in self.model_fields_set:
                self.days_before = 0
            if self.days_before and self.days_before >= self.every.shortest_days:
                raise ValueError("Days of notice must be shorter than the time between two reminders")
        if self.schedule == "weekly":
            if (
                self.date_field is not None
                or not self.weekdays
                or len(set(self.weekdays)) != len(self.weekdays)
                or any(day < 0 or day > 6 for day in self.weekdays)
                or self.offset_days
            ):
                raise ValueError(
                    "Weekly reminders need unique weekdays 0 Monday through 6 Sunday and no date field or offset"
                )
        elif self.date_field is None or self.weekdays or self.schedule != "relative" and self.offset_days:
            raise ValueError(
                "All reminders except weekly ones need a date field; only relative reminders accept offset_days"
            )
        return self


class PutType(Contract):
    op: Literal["schema.put_type"]
    key: Key
    definition: TypeDef


class CreateRecord(Contract):
    op: Literal["records.create"]
    key: Key
    type_key: Key
    data: dict[Key, Value]
    visibility: Literal["household", "adults", "private"] = "household"


class UpdateRecord(Contract):
    op: Literal["records.update"]
    key: Key
    data: dict[Key, Value]
    visibility: Literal["household", "adults", "private"] | None = Field(
        default=None, description="Only the person who added the record may change who sees it"
    )


class ArchiveRecord(Contract):
    op: Literal["records.archive", "records.restore"]
    key: Key


class PutRelation(Contract):
    """Kept for households that already use it. New collections use a field of kind record."""

    op: Literal["schema.put_relation"]
    key: Key
    label: Label
    from_type: Key
    to_type: Key


class LinkRecord(Contract):
    op: Literal["records.link"]
    key: Key
    relation_key: Key
    from_key: Key
    to_key: Key


class UnlinkRecord(Contract):
    op: Literal["records.unlink"]
    key: Key


class PutPage(Contract):
    op: Literal["ui.put_page"]
    key: Key = Field(
        description="Stable page key. Use home to configure the household homepage; other keys configure custom spaces."
    )
    definition: PageDef


class BlockView(Contract):
    key: Key = Field(description="The key of a block on the shared page")
    hidden: bool = False
    where: list[Predicate] = Field(
        default_factory=list, max_length=4, description="Extra filters; they only narrow what the block shows"
    )


class ArrangePage(Contract):
    """How one person sees a shared page. Never changes the page or what anyone else sees."""

    op: Literal["ui.arrange_page"]
    key: Key
    components: list[BlockView] = Field(
        max_length=20,
        description="Blocks in this person's order. Unlisted blocks keep their shared place. Empty returns to the shared page.",
    )

    @model_validator(mode="after")
    def unique_components(self):
        if len({c.key for c in self.components}) != len(self.components):
            raise ValueError("List each block once")
        return self


class PutQuery(Contract):
    op: Literal["query.save"]
    key: Key
    definition: Query


class PutWorkflow(Contract):
    op: Literal["workflow.put"]
    key: Key
    definition: WorkflowDef


class SetTheme(Contract):
    op: Literal["ui.set_theme"]
    scheme: Literal["light", "dark", "auto"] = "light"
    accent: Literal["teal", "blue", "violet", "forest", "ocean", "sunset", "plum", "slate", "telegram"] = (
        "teal"
    )
    density: Literal["comfortable", "compact"] = "comfortable"


class AttachFile(Contract):
    op: Literal["files.attach"]
    key: Key
    upload_id: str = Field(
        pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )


class ArchiveConfig(Contract):
    op: Literal["config.archive", "config.restore"]
    kind: Literal["type", "page", "query", "relation", "workflow"]
    key: Key


class ArchiveFile(Contract):
    op: Literal["files.archive", "files.restore"]
    key: Key


Operation = Annotated[
    PutType
    | CreateRecord
    | UpdateRecord
    | ArchiveRecord
    | PutRelation
    | LinkRecord
    | UnlinkRecord
    | PutPage
    | ArrangePage
    | PutQuery
    | PutWorkflow
    | SetTheme
    | ArchiveConfig
    | AttachFile
    | ArchiveFile,
    Field(discriminator="op"),
]


class ChangeRequest(Contract):
    protocol: Literal["household.v1"] = "household.v1"
    expected_version: int = Field(
        ge=0,
        description="The household version last read. Only a later change to the same items is a conflict",
    )
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_:-]+$")
    summary: str = Field(min_length=1, max_length=240)
    operations: list[Operation] = Field(min_length=1, max_length=200)


class UndoRequest(Contract):
    expected_version: int = Field(ge=1, description="The household version last read")
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_:-]+$")
