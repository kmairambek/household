"""Narrow model output grammars to the current task and permitted record schema.

The kernel remains authoritative. These restrictions improve local model
reliability and prevent a question from accidentally becoming a write request.
"""

import copy
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from household_sdk.contracts import ICONS, Contract, Key, Label, TypeDef

from .kernel import fail
from .page_drafts import DraftField, PageDraft, free_key, link_fields, with_own_title  # noqa: F401
from .reminder_drafts import INSTRUCTION as REMINDER_INSTRUCTION
from .telegram_messages import message as text_for


class DraftView(Contract):
    kind: Literal["table", "form", "cards", "gallery"]
    title: Label
    fields: list[Key] = Field(default_factory=list, max_length=12)
    span: Literal["full", "half"] = "full"


class DraftType(TypeDef):
    fields: list[DraftField] = Field(min_length=1, max_length=32)

    _title = model_validator(mode="before")(with_own_title)


class AppDraft(Contract):
    summary: str = Field(min_length=1, max_length=240)
    reply: str = Field(
        default="",
        max_length=3500,
        description="Complete direct answer to the user, separate from the short audit title",
    )
    key: Key
    definition: DraftType
    title: Label
    description: str = Field(default="", max_length=240)
    icon: str | None = Field(default=None, max_length=40)
    views: list[DraftView] = Field(default_factory=list, max_length=8)
    limitation: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_view_fields(self):
        fields = {field.key for field in self.definition.fields}
        if any(set(view.fields) - fields for view in self.views):
            raise ValueError("Views may only name fields from the declared type")
        return self

    def to_plan(self, types=None, occupied=(), locale="en"):
        names = {self.definition.label.casefold(), self.definition.plural.casefold()}
        for existing in (types or {}).values():
            if names & {existing["label"].casefold(), existing["plural"].casefold()}:
                # Two collections with one name would split a family's entries.
                reply = text_for("already_have", locale=locale, name=existing["plural"])
                return {"summary": self.summary, "reply": reply, "limitation": reply, "operations": []}
        key = free_key(self.key, occupied)
        definition = self.definition.model_dump()
        known = {**{name: name for name in types or {}}, self.key: key}
        definition["fields"] = [f.model_dump() for f in link_fields(self.definition.fields, known)]
        views = list(self.views)
        if not any(field["kind"] == "file" for field in definition["fields"]):
            views = [v.model_copy(update={"kind": "cards"}) if v.kind == "gallery" else v for v in views]
        if not any(view.kind != "form" for view in views):
            views.insert(0, DraftView(kind="table", title=self.definition.plural))
        if not any(view.kind == "form" for view in views):
            title = text_for("add_entry", locale=locale, label=self.definition.label)
            views.append(DraftView(kind="form", title=title[:100]))
        return {
            "summary": self.summary,
            "reply": self.reply,
            "limitation": self.limitation,
            "operations": [
                {"op": "schema.put_type", "key": key, "definition": definition},
                {
                    "op": "ui.put_page",
                    "key": key,
                    "definition": {
                        "title": self.title,
                        "description": self.description,
                        "icon": self.icon if self.icon in ICONS else None,
                        "policy": self.definition.policy.model_dump(),
                        "components": [
                            {"key": f"view_{index}", "type_key": key, **view.model_dump()}
                            for index, view in enumerate(views, start=1)
                        ],
                    },
                },
            ],
        }


@lru_cache(maxsize=32)
def intent_tables(locale="en"):
    language = (locale or "en").split("-")[0].lower()
    if not re.fullmatch(r"[a-z]{2,3}", language):
        language = "en"
    tables = []
    for name in dict.fromkeys((language, "en")):
        path = Path(__file__).with_name("locales") / f"{name}.json"
        if path.exists():
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or any(
                not isinstance(v, list)
                or len(v) > 120
                or any(not isinstance(s, str) or len(s) > 100 for s in v)
                for k, v in data.items()
                if k != "language_name"
            ):
                raise ValueError("Intent locale catalogs contain bounded lists of phrases")
            tables.append(data)
    return tables


@lru_cache(maxsize=1)
def bundled_tables():
    """Every installed language. People often write in a language other than the interface."""
    names = sorted(path.stem for path in Path(__file__).with_name("locales").glob("*.json"))
    return [intent_tables(name)[0] for name in names]


def bundled_phrases(group):
    return [phrase for table in bundled_tables() for phrase in table.get(group, [])]


def phrase_pattern(phrases):
    """Locale phrases as a pattern; a trailing * matches any ending of that word."""
    return "|".join(
        r"\s+".join(
            re.escape(word[:-1].casefold()) + r"\w*" if word.endswith("*") else re.escape(word.casefold())
            for word in phrase.split()
        )
        for phrase in phrases
    )


def starts_phrase(text, phrases):
    return any(
        text == phrase.casefold()
        or text.startswith(phrase.casefold() + " ")
        or text.startswith(phrase.casefold() + "?")
        or text.startswith(phrase.casefold() + ",")
        for phrase in phrases
    )


def contains_phrase(text, phrases):
    return any(re.search(r"(?<!\w)" + re.escape(phrase.casefold()) + r"(?!\w)", text) for phrase in phrases)


def command_text(message, locale="en"):
    text = message.strip().rstrip(".!?")
    prefixes = [p for table in intent_tables(locale) for p in table.get("prefixes", [])]
    for _ in range(4):
        matched = next((p for p in prefixes if starts_phrase(text.casefold(), [p])), None)
        stripped = text[len(matched) :].lstrip(" ,") if matched else text
        if stripped == text:
            break
        text = stripped
    return text


def intent_for(message, context, locale="en"):
    text = command_text(message, locale).casefold()
    tables = intent_tables(locale)

    def phrases(group):
        return [phrase for table in tables for phrase in table.get(group, [])]

    # A page-location prefix followed by an imperative changes that page.
    # It must not be confused with a request to read records in a collection.
    if any(
        re.match(
            rf"(?:{phrase_pattern(table['page_places'])})\s+(?:{phrase_pattern(table['page_place_verbs'])})\b",
            text,
        )
        for table in bundled_tables()
        if table.get("page_places") and table.get("page_place_verbs")
    ):
        return "build"
    if starts_phrase(text, phrases("read")) or starts_phrase(text, phrases("reminder_questions")):
        return "read"
    has_types = any(r["kind"] == "type" for r in context["resources"])
    asks = [*phrases("reminder_words"), *(p for g in ("build", "add", "update") for p in phrases(g))]
    if contains_phrase(text, phrases("reminder_words")) and starts_phrase(text, asks):
        # Without a collection there is nothing yet that a reminder could be about.
        return "remind" if has_types else "create_space"
    configuration = contains_phrase(text, phrases("configuration")) or page_signal(text, locale)
    if starts_phrase(text, phrases("build")):
        if (
            contains_phrase(text, phrases("space_nouns"))
            and not contains_phrase(text, phrases("advanced"))
            and not page_signal(text, locale)
        ):
            return "create_space"
        return "build"
    if has_types and not configuration:
        if starts_phrase(text, phrases("archive")):
            return "archive"
        if starts_phrase(text, phrases("restore")):
            return "restore_help"
        if starts_phrase(text, phrases("update")):
            return "update"
        if starts_phrase(text, phrases("add")):
            return "add"
    if configuration and any(starts_phrase(text, phrases(group)) for group in ("update", "add")):
        return "build"
    # Unknown utterances never gain writes, even after the model reads records.
    return "unknown"


def page_signal(message, locale="en"):
    text = command_text(message, locale).casefold()
    return bool(re.search(rf"\b(?:{phrase_pattern(bundled_phrases('page_words'))})\b", text))


def names_configuration(message, locale="en"):
    """The message names a part of the app, so it changes that part rather than starting something new."""
    text = command_text(message, locale).casefold()
    words = [
        phrase
        for table in bundled_tables()
        for group, phrases in table.items()
        if group in ("configuration", "advanced") or group.startswith("theme_")
        for phrase in phrases
    ]
    return contains_phrase(text, words) or page_signal(message, locale)


def page_draft_request(message, context, intent, locale="en"):
    return intent == "build" and (page_signal(message, locale) or bool(context.get("current_page_key")))


def value_schema(field, people=()):
    kind = field["kind"]
    low, high = (field.get(end) for end in ("min", "max"))
    base = {
        "text": {"type": "string", "maxLength": 4000},
        "number": {
            "type": "number",
            "minimum": -1e15 if low is None else low,
            "maximum": 1e15 if high is None else high,
        },
        "money": {"type": "string", "pattern": r"^-?\d+(\.\d{1,2})?$"},
        "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "datetime": {"type": "string", "format": "date-time"},
        "boolean": {"type": "boolean"},
        "choice": {"type": "string", "enum": field["options"]},
        "tags": {
            "type": "array",
            "items": {"type": "string", "pattern": r"^[^,\s][^,]*$", "maxLength": 60},
            "minItems": 1,
            "maxItems": 20,
        },
        "link": {"type": "string", "pattern": r"^https://\S+$", "maxLength": 2000},
        "member": {"type": "string", "enum": list(people) or ["member_0"]},
        "record": {
            "type": "string",
            "maxLength": 200,
            "description": f"The title of an entry in {field.get('type_key')}",
        },
    }[kind]
    return base if field.get("required") else {"anyOf": [base, {"type": "null"}]}


def record_data_schema(definition, create=False, people=()):
    return {
        "type": "object",
        # Only people add files.
        "properties": {
            f["key"]: value_schema(f, people) for f in definition["fields"] if f["kind"] != "file"
        },
        "additionalProperties": False,
        **(
            {"required": [f["key"] for f in definition["fields"] if f.get("required")]}
            if create
            else {"minProperties": 1}
        ),
    }


def returned_rows(results):
    return [row for result in results for row in result["result"]["rows"]]


def archive_rows(results):
    # Each deletion must be resolved by a query with one actual matching row.
    # A broad or truncated search is insufficient authority to choose an item.
    return [
        row
        for result in results
        if result["result"].get("total") == 1 and not result["result"].get("truncated")
        for row in result["result"]["rows"]
    ]


def prune_definitions(schema):
    definitions = schema.pop("$defs", {})
    needed = set()

    def collect(value):
        if isinstance(value, dict):
            ref = value.get("$ref", "")
            if ref.startswith("#/$defs/"):
                name = ref.split("/")[-1]
                if name not in needed:
                    needed.add(name)
                    collect(definitions[name])
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(schema)
    if needed:
        schema["$defs"] = {name: definitions[name] for name in sorted(needed)}
    return schema


def simplify_draft(schema):
    """A new field needs no permissions or removal flags; fewer choices help small models."""
    for name, extra in (("DraftField", ("read", "sealed", "hidden")), ("Policy", ("sealed",))):
        for prop in extra:
            schema.get("$defs", {}).get(name, {}).get("properties", {}).pop(prop, None)
    if "icon" in schema["properties"]:
        schema["properties"]["icon"] = {"anyOf": [{"type": "null"}, {"type": "string", "enum": list(ICONS)}]}
    return schema


# Files are added on their own screen, people arrange their own pages, and a linked field replaced relations.
NOT_FOR_MODELS = ("AttachFile", "ArchiveFile", "ArrangePage", "PutRelation", "LinkRecord", "UnlinkRecord")


def generation_schema(base, context, intent, results, request_key, cloud=False):
    if intent == "create_space":
        schema = simplify_draft(AppDraft.model_json_schema())
        schema["required"] = list(dict.fromkeys([*schema.get("required", []), "reply"]))
        return schema
    schema = copy.deepcopy(base)
    schema["required"] = list(dict.fromkeys([*schema.get("required", []), "reply"]))
    ops = schema["properties"]["operations"]
    queries = schema["properties"]["queries"]
    types = {r["key"]: r["body"] for r in context["resources"] if r["kind"] == "type"}
    people = [person["name"] for person in context.get("members", [])]
    definitions = schema["$defs"]
    if "Component" in definitions:
        kinds = definitions["Component"]["properties"]["kind"].get("enum", [])
        definitions["Component"]["properties"]["kind"]["enum"] = [
            kind for kind in kinds if kind != "daily_totals"
        ]
    if "oneOf" in ops.get("items", {}):
        ops["items"]["oneOf"] = [
            choice
            for choice in ops["items"]["oneOf"]
            if choice.get("$ref", "").split("/")[-1] not in NOT_FOR_MODELS
        ]
        ops["items"].pop("discriminator", None)
    if intent == "archive" and not cloud:
        # Voice does not preserve capitalization. Search the declared title with
        # the kernel's case-insensitive contains predicate, then require a unique
        # real result before allowing archival. Do not invent extra constraints
        # (such as an author's spelling from an earlier assistant summary).
        variants = []
        for key, definition in types.items():
            title = next((f for f in definition["fields"] if f["key"] == definition["title_field"]), None)
            if title is None:
                continue
            variant = copy.deepcopy(definitions["Query"])
            variant["properties"]["type_key"] = {"type": "string", "const": key}
            variant["properties"]["aggregate"] = {"type": "null"}
            variant["properties"]["where"] = {
                "type": "array",
                "minItems": 1,
                "maxItems": 1,
                "items": {
                    "type": "object",
                    "required": ["field", "op", "value"],
                    "additionalProperties": False,
                    "properties": {
                        "field": {"type": "string", "const": title["key"]},
                        "op": {
                            "type": "string",
                            "const": "contains" if title["kind"] in ("text", "link") else "eq",
                        },
                        "value": {"type": "string", "maxLength": 200}
                        if title["kind"] == "link"
                        else value_schema(title),
                    },
                },
            }
            variant["required"] = ["type_key", "where"]
            variants.append(variant)
        queries["items"] = {"anyOf": variants} if variants else {}
    if cloud:
        queries.update({"items": {}, "maxItems": 0})
    if intent == "restore_help" or not types and intent in ("read", "unknown", "add", "update", "archive"):
        ops.update({"items": {}, "maxItems": 0})
        queries.update({"items": {}, "maxItems": 0})
    elif intent in ("read", "unknown") or intent in ("update", "archive") and not results:
        ops.update({"items": {}, "maxItems": 0})
        if intent != "unknown" and not results and types and not cloud:
            queries["minItems"] = 1
            schema["required"] = ["summary", "reply", "queries"]
    elif intent == "add":
        variants = []
        key_prefix = "agent_" + hashlib.sha256(request_key.encode()).hexdigest()[:12]
        for key, definition in types.items():
            variant = copy.deepcopy(definitions["CreateRecord"])
            variant["properties"]["type_key"] = {"const": key, "type": "string"}
            variant["properties"]["data"] = record_data_schema(definition, create=True, people=people)
            variant["properties"]["key"] = {
                "type": "string",
                "enum": [f"{key_prefix}_{i}" for i in range(1, 41)],
            }
            variants.append(variant)
        ops["items"] = {"anyOf": variants}
    elif intent == "update" and results:
        variants = []
        rows = returned_rows(results)
        for key, definition in types.items():
            keys = list(dict.fromkeys(row["key"] for row in rows if row["body"]["type_key"] == key))
            if keys:
                variant = copy.deepcopy(definitions["UpdateRecord"])
                variant["properties"]["key"] = {"type": "string", "enum": keys}
                variant["properties"]["data"] = record_data_schema(definition, people=people)
                variants.append(variant)
        ops["items"] = {"anyOf": variants} if variants else {}
        if not variants:
            ops["maxItems"] = 0
    elif intent == "archive" and results:
        variants = []
        keys = list(dict.fromkeys(row["key"] for row in archive_rows(results)))
        if keys:
            archive = copy.deepcopy(definitions["ArchiveRecord"])
            archive["properties"]["op"] = {"type": "string", "const": "records.archive"}
            archive["properties"]["key"] = {"type": "string", "enum": keys}
            variants.append(archive)
        ops["items"] = {"anyOf": variants} if variants else {}
        if not variants:
            ops["maxItems"] = 0
    return prune_definitions(schema)


def validate_intent(plan, intent, results, cloud=False):
    if any(op.op.startswith("files.") for op in plan.operations):
        fail("unsupported_operation", "Use the attachment controls to manage files", 422)
    if intent in ("read", "unknown") and plan.operations:
        fail(
            "read_only_turn",
            "This is a data question. Request queries and then answer with zero operations.",
            422,
        )
    if intent == "restore_help" and (plan.operations or plan.queries):
        fail(
            "restore_via_activity",
            "Bring archived entries back from Removed items, under More. Archived records are not available to the assistant's read tools.",
            422,
        )
    if intent in ("update", "archive") and plan.operations:
        if cloud or not results:
            fail(
                "read_before_write",
                "Find the existing records with queries first. Return zero operations until the query results arrive.",
                422,
            )
        keys = {
            row["key"] for row in (archive_rows(results) if intent == "archive" else returned_rows(results))
        }
        allowed_op = "records.archive" if intent == "archive" else "records.update"
        if any(op.op != allowed_op or op.key not in keys for op in plan.operations):
            fail(
                "unobserved_record",
                "Only use record keys resolved by this turn's queries. Deletion requires a unique matching row. Do not invent keys, switch actions or save queries.",
                422,
            )
    if intent == "add" and any(op.op != "records.create" for op in plan.operations):
        fail(
            "add_records_only",
            "Add entries to an existing type using records.create. Do not change its schema or save queries.",
            422,
        )


def phase_instruction(intent, results, has_types=True):
    if not has_types and intent in ("read", "unknown", "add", "update", "archive"):
        return "This household has no collections yet, so there is nothing to look up. Return zero queries and zero operations. Answer the person directly, say that nothing is saved yet, and offer to set up a collection if they say what they want to keep. "
    if intent == "unknown":
        examples = ", ".join(repr(table["confirmations"][0]) for table in bundled_tables())
        return f"This turn is read-only because it does not contain a recognized self-contained mutation command. Put a direct, complete answer in reply, not a paraphrase of what the user said. You may read permitted records and answer, but MUST return zero operations for this entire turn, even after reading. For a bare confirmation such as {examples}, explain that no executable plan is pending, no changes were made, and ask for the full concrete command identifying the target and requested change. Do not call the user's message unfinished or ask for another confirmation. For questions about capabilities or a previous reply, answer that question directly and honestly. "
    if intent == "restore_help":
        return "The available tools cannot query archived records. Explain that the user can bring an archived entry back from Removed items, under More. Do not claim to have restored anything. Return zero operations and zero queries. "
    if intent == "remind":
        return REMINDER_INSTRUCTION
    if intent == "create_space":
        return "Design one collection for what the person wants to keep, as an AppDraft. Include every detail they mentioned as a field, and a short title field. Choose one stable snake_case key. Declare all record fields with their proper kinds and mark only mandatory fields required. The application binds every view to your declared type and atomically creates the type and page. Views can be table, cards, form, or gallery for a collection with photos or videos in a file field; do not invent filters, query keys, operations or record keys. Include a table and form unless the user asks otherwise. "
    if intent == "read" and results:
        return "The requested data was read. Answer the user's question using tool_results, including its exact count/value. Do not merely restate the request. Return operations:[] and queries:[] unless another narrower read is essential. "
    if intent in ("read", "update", "archive") and not results:
        return 'FIRST PHASE IS READ ONLY. Use the top-level queries array, never query.save. Return {"summary":"Look up the requested records","operations":[],"queries":[{"type_key":"<actual existing type key>","limit":25}]}. For counting, add "aggregate":"count". For updating or deleting, filter the requested title with op:contains (case-insensitive), never infer extra author or other filters from previous summaries. Omit aggregate for record lookups. A deletion must resolve a unique matching record; do not choose from ambiguous matches. A query is executed immediately and its real records will be supplied next. '
    if intent == "archive":
        return "The records were read. Delete means reversible archive, never permanent deletion. Return records.archive using only the EXACT key of a unique matching query result and queries:[]. Explain that the entry was archived and the latest change can be undone in Activity. If no unique match was found, narrow the query or explain the ambiguity with zero operations. "
    if intent == "update":
        return "The records were read. Now return records.update using an EXACT key from tool_results and only the field values requested by the user. Return queries:[] when applying the update. If no unique matching row was found, explain and return zero operations. "
    if intent == "add":
        return "Add to an existing type using records.create only. Follow each existing field's JSON type. Omit empty optional fields or use null. Choose a distinct allowed generated key for each new entry. "
    return ""
