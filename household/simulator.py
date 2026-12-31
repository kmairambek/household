"""Explicit deterministic scenarios for testing without a model or network service.

This is deliberately a small command interpreter. It does not claim to be Codex,
invent model output, or run arbitrary code supplied in a prompt.
"""

import re

from .kernel import digest
from .planning import command_text, contains_phrase, intent_for, intent_tables
from .telegram_messages import message as text_for

TEMPLATES = {
    "books": {
        "label": "Book",
        "plural": "Books",
        "page": "Reading list",
        "keywords": ("reading", "book"),
        "fields": [
            {"key": "title", "label": "Title", "kind": "text", "required": True},
            {"key": "author", "label": "Author", "kind": "text"},
            {"key": "rating", "label": "Rating", "kind": "number"},
            {"key": "finished", "label": "Finished", "kind": "boolean"},
        ],
        "complete": "finished",
        "completion_aliases": ("finished", "completed", "done"),
        "aliases": ("book", "books", "reading", "reading list"),
    },
    "tasks": {
        "label": "Task",
        "plural": "Tasks",
        "page": "Task list",
        "keywords": ("task", "chore"),
        "fields": [
            {"key": "title", "label": "Task", "kind": "text", "required": True},
            {"key": "due", "label": "Due date", "kind": "date"},
            {"key": "done", "label": "Done", "kind": "boolean"},
        ],
        "complete": "done",
        "completion_aliases": ("done", "completed"),
        "aliases": ("task", "tasks", "chore", "chores", "task list"),
    },
    "groceries": {
        "label": "Grocery",
        "plural": "Groceries",
        "page": "Grocery list",
        "keywords": ("grocery", "groceries", "shopping"),
        "fields": [
            {"key": "title", "label": "Item", "kind": "text", "required": True},
            {"key": "quantity", "label": "Quantity", "kind": "text"},
            {"key": "bought", "label": "Bought", "kind": "boolean"},
        ],
        "complete": "bought",
        "completion_aliases": ("bought", "purchased"),
        "aliases": ("grocery", "groceries", "grocery item", "grocery items", "shopping list"),
    },
    "meals": {
        "label": "Meal",
        "plural": "Meals",
        "page": "Meal planner",
        "keywords": ("meal", "dinner"),
        "fields": [
            {"key": "title", "label": "Meal", "kind": "text", "required": True},
            {"key": "day", "label": "Day", "kind": "date"},
            {"key": "notes", "label": "Notes", "kind": "text"},
        ],
        "complete": None,
        "completion_aliases": (),
        "aliases": ("meal", "meals", "meal planner", "dinner", "dinners"),
    },
}


def reply(summary, operations=None):
    return {"summary": summary[:240], "operations": operations or []}


def matching_types(category, types):
    aliases = set(TEMPLATES[category]["aliases"])
    return [
        key
        for key, definition in types.items()
        if any(
            str(value).replace("_", " ").casefold() in aliases
            for value in (key, definition.get("label", ""), definition.get("plural", ""))
        )
    ]


def named_record(read, type_key, title_field, title):
    result = read(
        {
            "type_key": type_key,
            "where": [{"field": title_field, "op": "contains", "value": title}],
            "limit": 25,
        }
    )
    if result.get("truncated"):
        return None
    matches = [
        row
        for row in result["rows"]
        if str(row["body"]["data"].get(title_field, "")).casefold() == title.casefold()
    ]
    return matches[0] if len(matches) == 1 else None


def template_operations(key, template):
    return [
        {
            "op": "schema.put_type",
            "key": key,
            "definition": {
                "label": template["label"],
                "plural": template["plural"],
                "title_field": "title",
                "fields": template["fields"],
                "policy": {"read": "household", "write": "household"},
            },
        },
        {
            "op": "ui.put_page",
            "key": key,
            "definition": {
                "title": template["page"],
                "description": "A shared space for your household.",
                "components": [
                    {
                        "key": "entries",
                        "kind": "table",
                        "title": template["plural"],
                        "type_key": key,
                        "fields": [f["key"] for f in template["fields"]],
                    },
                    {
                        "key": "add_entry",
                        "kind": "form",
                        "title": f"Add {template['label'].lower()}",
                        "type_key": key,
                    },
                ],
            },
        },
    ]


def simulate_theme(message, context, locale):
    tables = intent_tables(locale)
    text = command_text(message, locale).casefold()
    if intent_for(message, context, locale) != "build" or not contains_phrase(
        text, [phrase for table in tables for phrase in table.get("theme_words", [])]
    ):
        return None
    selections = {}
    for attribute, values in (
        ("scheme", ("light", "dark", "auto")),
        ("accent", ("teal", "blue", "violet", "forest", "ocean", "sunset", "plum", "slate", "telegram")),
    ):
        matches = [
            value
            for value in values
            if contains_phrase(
                text, [word for table in tables for word in table.get(f"theme_{attribute}_{value}", [])]
            )
        ]
        if len(matches) > 1:
            return reply(text_for("simulator_theme_conflict", locale=locale))
        if matches:
            selections[attribute] = matches[0]
    if not selections:
        return reply(text_for("simulator_theme_missing", locale=locale))
    current = next((r["body"] for r in context["resources"] if r["kind"] == "theme"), {})
    operation = {
        "op": "ui.set_theme",
        "scheme": "light",
        "accent": "teal",
        "density": "comfortable",
        **current,
        **selections,
    }
    return reply(text_for("simulator_theme_updated", locale=locale), [operation])


def simulate(message, request_key, context, read, locale="en"):
    text = command_text(message, locale)
    lower = text.lower()
    if theme := simulate_theme(message, context, locale):
        return theme
    target = lower
    if lower.startswith("add ") and " to " in lower:
        target = lower.rsplit(" to ", 1)[1]
    elif lower.startswith("mark ") and " in " in lower:
        target = lower.rsplit(" in ", 1)[1]
    elif re.match(r"^(delete|remove|archive)\b", lower) and " from " in lower:
        target = lower.rsplit(" from ", 1)[1]
    elif lower.startswith("rename ") and " in " in lower:
        target = lower.rsplit(" in ", 1)[1]
    matches = [k for k, t in TEMPLATES.items() if any(w in target for w in t["keywords"])]
    types = {r["key"]: r["body"] for r in context["resources"] if r["kind"] == "type"}
    if not matches and re.match(r"(?i)^mark\b", text):
        matches = [k for k in TEMPLATES if matching_types(k, types) and TEMPLATES[k]["complete"]]
    if len(matches) != 1:
        return reply(
            'Simulator supports reading lists, tasks, groceries and meals. Try "Create a grocery list", "Add milk to grocery list", "Mark milk bought in groceries", or "Show groceries". Use Ollama for other requests.'
        )
    category = matches[0]
    template = TEMPLATES[category]
    candidates = matching_types(category, types)
    if len(candidates) > 1:
        return reply(
            f"Simulator: more than one matching {template['page'].lower()} exists. Use the relevant page to choose the list, or select a real model. Nothing was changed."
        )
    key = candidates[0] if candidates else category
    if re.match(r"(?i)^(?:please\s+)?(?:create|make|build|set up)\b", text):
        if key in types:
            return reply(
                f"Simulator: {template['page']} already exists. Add entries through its form or ask me to add one."
            )
        return reply(
            f"Simulator: created {template['page'].lower()} with a table and an entry form.",
            template_operations(key, template),
        )
    if key not in types:
        return reply(f"Simulator: create a {template['page'].lower()} first, then add or inspect entries.")
    definition = types[key]
    title_field = definition["title_field"]
    fields = {f["key"]: f for f in definition["fields"]}
    completion_fields = [
        k for k in template["completion_aliases"] if k in fields and fields[k]["kind"] == "boolean"
    ]
    completion = completion_fields[0] if len(completion_fields) == 1 else None
    archive = re.match(
        r"(?i)^(?:delete|remove|archive)\s+(.+?)\s+(?:from|in)\s+(?:the\s+|our\s+|my\s+)?(?:reading list|books|task list|tasks|chores|grocery list|groceries|shopping list|meal planner|meals)$",
        text,
    )
    if archive:
        title = archive.group(1).strip().strip('"')
        row = named_record(read, key, title_field, title)
        if not row:
            return reply(
                "Simulator: no unique matching entry was found. Specify its full title or use its page. Nothing was changed."
            )
        return reply(
            f"Simulator: archived {title}. You can undo the latest change in Activity.",
            [{"op": "records.archive", "key": row["key"]}],
        )
    rename = re.match(
        r"(?i)^rename\s+(.+?)\s+to\s+(.+?)\s+in\s+(?:the\s+|our\s+|my\s+)?(?:reading list|books|task list|tasks|chores|grocery list|groceries|shopping list|meal planner|meals)$",
        text,
    )
    if rename:
        old, new = (value.strip().strip('"') for value in rename.groups())
        row = named_record(read, key, title_field, old)
        if not row:
            return reply(
                "Simulator: no unique matching entry was found. Specify its full title or use its page. Nothing was changed."
            )
        return reply(
            f"Simulator: renamed {old} to {new}.",
            [{"op": "records.update", "key": row["key"], "data": {title_field: new}}],
        )
    add = re.match(
        r"(?i)^add\s+(.+?)\s+to\s+(?:the\s+|my\s+|our\s+)?(?:reading list|books|task list|tasks|chores|grocery list|groceries|shopping list|meal planner|meals)$",
        text,
    )
    if add:
        title = add.group(1).strip().strip('"')
        data = {title_field: title}
        if category == "books" and "author" in fields and " by " in title:
            data[title_field], data["author"] = title.rsplit(" by ", 1)
        if completion:
            data[completion] = False
        required_unknown = [f["key"] for f in fields.values() if f.get("required") and f["key"] not in data]
        if required_unknown:
            return reply(
                "Simulator cannot infer this custom form's required fields. Use its form or select a real model."
            )
        return reply(
            f"Simulator: added {data[title_field]}.",
            [
                {
                    "op": "records.create",
                    "key": "sim_" + digest({"key": request_key})[:20],
                    "type_key": key,
                    "data": data,
                }
            ],
        )
    mark = re.match(
        r"(?i)^mark\s+(.+?)\s+(?:done|completed|finished|bought|purchased)(?:\s+in\s+(?:the\s+)?(?:reading list|books|task list|tasks|chores|grocery list|groceries|shopping list))?$",
        text,
    )
    if mark and not completion:
        return reply(
            "Simulator: this list does not have one unambiguous supported completion field. Use its form to select the field. Nothing was changed."
        )
    if mark and completion:
        title = mark.group(1).strip().strip('"')
        row = named_record(read, key, title_field, title)
        if not row:
            return reply(
                "Simulator: no unique matching entry was found. Use the full title or edit it in its form."
            )
        return reply(
            f"Simulator: marked {title} complete.",
            [{"op": "records.update", "key": row["key"], "data": {completion: True}}],
        )
    if re.match(r"(?i)^(?:show|list|how many|count|what)\b", text):
        result = read({"type_key": key, "limit": 8, "aggregate": "count"})
        names = ", ".join(str(r["body"]["data"].get(title_field, "Untitled")) for r in result["rows"])
        return reply(
            f"Simulator: {result['total']} visible {template['plural'].lower()}. "
            + ("First entries: " + names if names else "No entries yet.")
        )
    return reply(
        f'Simulator supports "Add item to {template["page"].lower()}" and "Show {template["plural"].lower()}". Select a real model for other requests.'
    )
