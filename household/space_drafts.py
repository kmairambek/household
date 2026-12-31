"""What a model says about a new space, and how that becomes one change: a collection, its page, reminders."""

from typing import get_args

from pydantic import Field, model_validator

from household_sdk.contracts import ICONS, Contract, FieldDef, Key, Label, TypeDef

from .page_drafts import (
    QUESTION,
    DraftBlock,
    DraftField,
    PageDraft,
    free_key,
    link_fields,
    simplify_draft,
    with_own_title,
)
from .reminder_drafts import ReminderTimes
from .telegram_messages import message as text_for

# The compiler decides these for a new space, or nothing in it could use them yet.
SETTLED = (
    "key",
    "type_key",
    "date_field",
    "filters",
    "order_by",
    "descending",
    "limit",
    "top",
    "others",
    "compare",
    "rail",
)
KINDS = get_args(DraftBlock.model_fields["kind"].annotation)


class SpaceType(TypeDef):
    fields: list[DraftField] = Field(min_length=1, max_length=32)

    _title = model_validator(mode="before")(with_own_title)


class SpaceReminder(ReminderTimes):
    label: Label = Field(description="What to do, in the user's language")


class SpaceDraft(Contract):
    summary: str = Field(min_length=1, max_length=240)
    reply: str = Field(default="", max_length=3500)  # Accepted and not used: the app says what it made.
    key: Key
    definition: SpaceType
    title: Label
    description: str = Field(default="", max_length=240)
    icon: str | None = Field(default=None, max_length=40)
    blocks: list[DraftBlock] = Field(
        default_factory=list,
        max_length=8,
        description="What the page shows. Usually one table and one form. Add a metric, a chart or an agenda only when the user asks for totals, statistics or a calendar.",
    )
    reminders: list[SpaceReminder] = Field(
        default_factory=list,
        max_length=3,
        description="One for each reminder the user asks for. date_field is one of the fields declared above.",
    )
    limitation: str = Field(default="", max_length=1000)  # As with reply: small models fill it with noise.
    question: str | None = QUESTION

    def to_plan(self, context, types, occupied=(), locale="en"):
        """`types` are whole definitions; `context` is what the person may see."""
        names = {self.definition.label.casefold(), self.definition.plural.casefold()}
        for existing in types.values():
            if names & {existing["label"].casefold(), existing["plural"].casefold()}:
                # Two collections with one name would split a family's entries.
                reply = text_for("already_have", locale=locale, name=existing["plural"])
                return {"summary": self.summary, "reply": reply, "limitation": reply, "operations": []}
        key = free_key(self.key, occupied)
        definition = self.definition.model_dump()
        known = {**{name: name for name in types}, self.key: key}
        definition["fields"] = [f.model_dump() for f in link_fields(self.definition.fields, known)]
        if not {field["kind"] for field in definition["fields"]} & {"text", "choice"}:
            # A date and a price alone do not say which entry this is.
            name = free_key("name", {field["key"] for field in definition["fields"]})
            named = FieldDef(key=name, label=text_for("entry_name", locale=locale), kind="text")
            definition["fields"].insert(0, named.model_dump())
            definition["title_field"] = name
        taken, rules = {*occupied, key}, []
        for reminder in self.reminders:
            rule, added = reminder.rule(reminder.label, key, definition["fields"], locale)
            if added:
                definition["fields"].append(added.model_dump())
            name = free_key("reminder", taken)
            taken.add(name)
            rules.append({"op": "workflow.put", "key": name, "definition": rule.model_dump()})
        page, left_out = self.page(context, key, definition, locale)
        note = text_for("blocks_left_out", locale=locale, names=", ".join(left_out)) if left_out else ""
        # Said by the app from what was really made. A model invents entries and totals here.
        labels = ", ".join(field["label"] for field in definition["fields"])
        said = [text_for("space_ready", locale=locale, title=self.title, fields=labels)]
        said += [text_for("space_reminder", locale=locale, label=r.label) for r in self.reminders]
        return {
            "summary": self.summary,
            "reply": "\n".join(said),
            "limitation": note,
            "operations": [
                {"op": "schema.put_type", "key": key, "definition": definition},
                *page,
                *rules,
            ],
        }

    def page(self, context, key, definition, locale):
        """The page's operations. A block this collection cannot fill is named instead of failing the rest."""
        resources = [r for r in context["resources"] if r["kind"] == "query"]
        resources.append({"kind": "type", "key": key, "body": definition})

        def compiled(blocks):
            draft = PageDraft(
                summary=self.summary,
                page_key=key,
                title=self.title,
                description=self.description,
                blocks=blocks,
            )
            return draft.to_plan(
                {"resources": resources},
                policy=self.definition.policy,
                icon=self.icon if self.icon in ICONS else None,
            )["operations"]

        fields = {field["key"]: field["kind"] for field in definition["fields"]}
        kept, left_out = [], []
        for block in self.blocks:
            changes = {"type_key": None if block.kind == "text" else key, "key": None, "rail": None}
            if block.kind == "gallery" and "file" not in fields.values():
                changes["kind"] = "cards"
            block = block.model_copy(
                update={**changes, "fields": [name for name in block.fields if name in fields]}
            )
            try:
                compiled([block])
            except ValueError:
                left_out.append(block.title)
            else:
                kept.append(block)
        shown = {block.kind for block in kept}
        if not shown & {"table", "list", "cards", "gallery", "agenda"}:
            kept.insert(0, DraftBlock(kind="table", title=self.definition.plural, type_key=key))
        if "form" not in shown:
            title = text_for("add_entry", locale=locale, label=self.definition.label)
            kept.append(DraftBlock(kind="form", title=title[:100], type_key=key))
        return compiled(kept), left_out


def space_schema(reminders=True):
    """The draft, without what the compiler settles. Reminders are offered only to a message about them."""
    schema = simplify_draft(SpaceDraft.model_json_schema())
    del schema["properties"]["reply"], schema["properties"]["limitation"]
    block = schema["$defs"]["DraftBlock"]["properties"]
    for name in SETTLED:
        block.pop(name, None)
    if reminders:
        schema["required"].append("reminders")
        schema["properties"]["reminders"]["minItems"] = 1
    else:
        del schema["properties"]["reminders"], schema["$defs"]["SpaceReminder"]
    return schema


INSTRUCTION = (
    "Design one collection for what the person wants to keep. Include every detail they "
    "mentioned as a field, and a short title field. Choose one stable snake_case key. Declare all fields with "
    "their proper kinds and mark only mandatory fields required. The application binds every block to your "
    "collection and creates everything in one change. Include a table and a form unless the user asks "
    "otherwise, and a gallery for photos or videos in a file field. "
)
