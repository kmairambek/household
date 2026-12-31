"""What a model says about a reminder, and how that becomes a checked change."""

from typing import Literal, get_args

from pydantic import Field

from household_sdk.contracts import Contract, FieldDef, Key, Label, Repeat, WorkflowDef

from .page_drafts import QUESTION, free_key
from .telegram_messages import message as text_for

Unit = Literal["hour", "day", "week", "month", "year"]
# Names, because a small model that has to count weekdays from zero counts from one.
Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS = get_args(Weekday)
SCHEDULES = {
    "repeats": "every",
    "on_weekdays": "weekly",
    "birthday_or_anniversary": "yearly",
    "once_before_a_date": "date",
    "once_after_a_date": "relative",
}


class ReminderTimes(Contract):
    """When to remind, in words a small model does not mix up."""

    schedule: Literal[tuple(SCHEDULES)] = Field(
        description="birthday_or_anniversary: only for a birthday, a wedding day and the like. "
        "on_weekdays: on named weekdays. repeats: again and again, every so many hours, days, weeks, months "
        "or years, also when the user says every month. once_before_a_date: one time for each entry, on or "
        "before its date. once_after_a_date: one time, some days after its date. "
        "A week before or two days before is not a schedule: it belongs in days_early."
    )
    days_early: int = Field(
        default=0,
        ge=0,
        le=365,
        description="How many days earlier to remind: 7 for a week before, 2 for two days before, "
        "1 for the day before, 0 when the user does not ask for it.",
    )
    count: int = Field(
        default=1, ge=1, le=366, description="Only for repeats: the number, 3 for every 3 days"
    )
    unit: Unit = Field(default="day", description="Only for repeats: the unit, day for every 3 days")
    time: str | None = Field(
        default=None,
        pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$",
        description="Only for repeats, and only when the user names a time of day, such as 20:00. Otherwise null.",
    )
    date_field: Key | None = Field(
        default=None,
        description="The field of this collection that the reminder counts from. null when no field says that.",
    )
    new_date_field: Label | None = Field(
        default=None,
        description="Only when date_field is null: a short name for the missing field in the user's language, saying when it was last done or is next due",
    )
    date_says: Literal["due_next", "done_last"] = Field(
        default="done_last",
        description="What date_field says. due_next: a due date, deadline or expiry. done_last: when it was done the last time.",
    )
    entries: Literal["each", "newest"] = Field(
        default="each",
        description="Only for repeats. newest: a diary or log where a missing new entry matters. Otherwise each.",
    )
    until_field: Key | None = Field(
        default=None,
        description="Only for repeats: a date field after which it stops, if the user asks for it",
    )
    weekdays: list[Weekday] = Field(
        default_factory=list, max_length=7, description="Only for on_weekdays: the days the user names"
    )
    days_after: int = Field(
        default=0, ge=0, le=365, description="Only for once_after_a_date: days after the date"
    )
    recipients: Literal["self", "adults", "household"] = Field(
        default="self",
        description="self when the user says me. household when the user says us, we, everyone or the family.",
    )

    def rule(self, label, type_key, fields, locale="en"):
        """The checked reminder, and the field to add when the collection has no date to count from."""
        every, schedule, added = None, SCHEDULES[self.schedule], None
        kinds = {
            f["key"]: f["kind"] for f in fields if f["kind"] in ("date", "datetime") and not f.get("hidden")
        }
        if schedule == "every":
            diary = self.entries == "newest"
            every = Repeat(
                count=self.count,
                unit=self.unit,
                time=None if self.unit == "hour" else self.time,
                date_means="next" if self.date_says == "due_next" and not diary else "last",
                entries=self.entries,
                until_field=self.until_field
                if kinds.get(self.until_field) == "date" and self.until_field != self.date_field and not diary
                else None,
            )
        field = None
        if schedule != "weekly":
            wanted = ["date"] if not every else ["datetime"] if every.unit == "hour" else ["date", "datetime"]
            able = [key for key, kind in kinds.items() if kind in wanted]
            if self.date_field in able:
                field = self.date_field
            elif able and not self.new_date_field:
                field = able[0]
            else:
                coming = every is None or every.date_means == "next"
                name = "next_time" if coming else "last_time"
                field = free_key(name, {f["key"] for f in fields})
                added = FieldDef(
                    key=field, label=self.new_date_field or text_for(name, locale=locale), kind=wanted[0]
                )
        most = every.shortest_days - 1 if every else 365
        rule = WorkflowDef(
            label=label,
            type_key=type_key,
            schedule=schedule,
            every=every,
            date_field=field,
            days_before=max(0, min(self.days_early, most)),
            offset_days=self.days_after if schedule == "relative" else 0,
            weekdays=sorted({WEEKDAYS.index(day) for day in self.weekdays}) if schedule == "weekly" else [],
            recipients=self.recipients,
        )
        return rule, added


class ReminderDraft(ReminderTimes):
    summary: str = Field(min_length=1, max_length=240, description="Short audit title")
    reply: str = Field(default="", max_length=3500, description="Complete concise answer to the user")
    type_key: Key | None = Field(
        default=None,
        description="The existing collection whose entries this is about. null when none of them fits.",
    )
    label: Label = Field(description="What to do, in the user's language, such as Water the plants")
    replaces: Key | None = Field(
        default=None, description="Key of the existing reminder to change; null for a new reminder"
    )
    limitation: str = Field(
        default="",
        max_length=1000,
        description="A requested part that cannot be represented; otherwise empty",
    )
    question: str | None = QUESTION

    def to_plan(self, types, reminders, occupied=(), locale="en"):
        """`types` are whole definitions, hidden fields included, so that nothing is lost by adding one."""
        if self.type_key not in types:
            raise ValueError("type_key must be one of the existing collections")
        definition, operations, note = types[self.type_key], [], ""
        rule, added = self.rule(self.label, self.type_key, definition["fields"], locale)
        if added:
            fields = [*definition["fields"], added.model_dump()]
            operations.append(
                {
                    "op": "schema.put_type",
                    "key": self.type_key,
                    "definition": {**definition, "fields": fields},
                }
            )
            note = text_for("reminder_new_field", locale=locale, field=added.label)
        key = self.replaces if self.replaces in reminders else free_key("reminder", {*reminders, *occupied})
        operations.append({"op": "workflow.put", "key": key, "definition": rule.model_dump()})
        return {
            "summary": self.summary,
            "reply": "\n\n".join(part for part in (self.reply, note) if part),
            "limitation": self.limitation,
            "operations": operations,
        }


# What the model reads and fills in first. Settling the collection before the schedule works better.
ORDER = ("summary", "reply", "type_key", "label", "replaces")


def reminder_schema(context):
    """The draft, narrowed to the collections, dates and reminders this household has."""
    schema = ReminderDraft.model_json_schema()
    parts = schema["properties"]
    schema["properties"] = {name: parts[name] for name in (*ORDER, *(n for n in parts if n not in ORDER))}
    types = [r for r in context["resources"] if r["kind"] == "type"]
    dates = [f["key"] for r in types for f in r["body"]["fields"] if f["kind"] in ("date", "datetime")]
    choices = {
        "type_key": [r["key"] for r in types],
        "date_field": dates,
        "until_field": dates,
        "replaces": [r["key"] for r in context["resources"] if r["kind"] == "workflow"],
    }
    for name, values in choices.items():
        known = [{"type": "string", "enum": list(dict.fromkeys(values))}] if values else []
        schema["properties"][name] = {
            "anyOf": [*known, {"type": "null"}],
            "description": schema["properties"][name]["description"],
        }
    schema["required"] = [name for name in schema["properties"] if name != "limitation"]
    return schema


def reminder_context(context):
    """Only what a reminder needs to know: collections, their fields and the reminders already there."""
    return {
        "collections": [
            {
                "type_key": r["key"],
                "name": r["body"]["plural"],
                "fields": [
                    {"key": f["key"], "label": f["label"], "kind": f["kind"]} for f in r["body"]["fields"]
                ],
            }
            for r in context["resources"]
            if r["kind"] == "type"
        ],
        "reminders": [
            {"key": r["key"], **{k: r["body"][k] for k in ("label", "type_key", "schedule", "date_field")}}
            for r in context["resources"]
            if r["kind"] == "workflow"
        ],
    }


INSTRUCTION = (
    "Describe the reminder the user asks for. Choose the collection whose entries the "
    "reminder is about. Take the schedule, the number, the unit, the weekdays and the time from the user's "
    "words, and never invent a time or an end. Choose date_field only when its label says when the thing was "
    "done last, or when it is due; otherwise leave it null and give new_date_field a short name. "
)
