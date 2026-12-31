"""Turn a template file into operations that fit one household.

A file never touches what is already there. Everything it adds gets a key nothing uses, and everything it
mentions has to be in the file itself.
"""

import copy
import re
from datetime import timedelta

from pydantic import TypeAdapter, ValidationError

from household_sdk.templates import Part, Sample

from .kernel import fail, resources
from .page_drafts import free_key

KINDS = {
    "schema.put_type": "type",
    "schema.put_relation": "relation",
    "query.save": "query",
    "ui.put_page": "page",
    "workflow.put": "workflow",
    "records.create": "record",
    "records.link": "edge",
}
PARTS, SAMPLES = TypeAdapter(list[Part]), TypeAdapter(list[Sample])


def in_language(words, locale):
    return words.get(locale) or words.get("en") or next(iter(words.values()), "")


def render(item, locale, today, with_samples=False):
    """The operations of a file, in one language and with real dates."""
    words = item.strings
    strings = {**next(iter(words.values()), {}), **words.get("en", {}), **words.get(locale, {})}

    def resolve(value):
        if isinstance(value, dict):
            return {key: resolve(part) for key, part in value.items()}
        if isinstance(value, list):
            return [resolve(part) for part in value]
        if isinstance(value, str) and value.startswith("$t:"):
            if value[3:] not in strings:
                raise ValueError(f"No words for {value[:60]}")
            return strings[value[3:]]
        if isinstance(value, str) and value.startswith("$date:"):
            match = re.fullmatch(r"\$date:today([+-]\d{1,3})", value)
            if not match or abs(int(match[1])) > 365:
                raise ValueError("Invalid template relative date")
            return (today + timedelta(days=int(match[1]))).isoformat()
        return value

    parts = PARTS.dump_python(PARTS.validate_python(resolve(copy.deepcopy(item.operations))))
    if with_samples:
        parts += SAMPLES.dump_python(SAMPLES.validate_python(resolve(copy.deepcopy(item.samples))))
    return parts


def relink(operations, names):
    """Replace every key an operation defines or mentions. A mention of something else is refused."""

    def new(kind, key):
        if (kind, key) not in names:
            raise ValueError(f"The {kind} {key} is not part of this template")
        return names[kind, key]

    linked = {
        op["key"]: {f["key"]: f["type_key"] for f in op["definition"]["fields"] if f["type_key"]}
        for op in operations
        if op["op"] == "schema.put_type"
    }
    result = copy.deepcopy(operations)
    for op in result:
        name, body = op["op"], op.get("definition")
        op["key"] = new(KINDS[name], op["key"])
        if name == "schema.put_type":
            for field in body["fields"]:
                field["type_key"] = field["type_key"] and new("type", field["type_key"])
        elif name == "schema.put_relation":
            op["from_type"], op["to_type"] = new("type", op["from_type"]), new("type", op["to_type"])
        elif name in ("query.save", "workflow.put"):
            body["type_key"] = new("type", body["type_key"])
        elif name == "ui.put_page":
            for block in body["components"]:
                for part, kind in (("type_key", "type"), ("query_key", "query")):
                    block[part] = block[part] and new(kind, block[part])
        elif name == "records.create":
            for field in linked.get(op["type_key"], {}).keys() & op["data"].keys():
                op["data"][field] = op["data"][field] and new("record", op["data"][field])
            op["type_key"] = new("type", op["type_key"])
        else:
            op["relation_key"] = new("relation", op["relation_key"])
            op["from_key"], op["to_key"] = new("record", op["from_key"]), new("record", op["to_key"])
    return result


def shorten(text, ending):
    return text[: 100 - len(ending)].rstrip() + ending


class Household:
    """What already has a key or a name here, so that several templates in one go do not collide."""

    def __init__(self, actor):
        self.keys, self.titles = {}, {"type": set(), "page": set()}
        for kind, key, archived, body in resources(actor).values_list("kind", "key", "archived", "body"):
            self.keys.setdefault(kind, set()).add(key)
            if not archived and kind in self.titles:
                self.titles[kind].add(self.title(body).casefold())

    @staticmethod
    def title(body):
        return body.get("plural") or body.get("title") or ""

    def fit(self, operations, name=""):
        """Free keys for everything, and titles people can tell apart."""
        defined = [(KINDS[op["op"]], op["key"]) for op in operations]
        names = {(kind, key): free_key(key, self.keys.get(kind, ())) for kind, key in dict.fromkeys(defined)}
        for (kind, _), key in names.items():
            self.keys.setdefault(kind, set()).add(key)
        operations = relink(operations, names)
        titled = [
            (KINDS[op["op"]], op["definition"], "plural" if op["op"] == "schema.put_type" else "title")
            for op in operations
            if KINDS[op["op"]] in self.titles
        ]
        ending, number = f" · {name}" if name else "", 2
        while any(shorten(body[part], ending).casefold() in self.titles[kind] for kind, body, part in titled):
            ending, number = (f" · {name} {number}" if name else f" {number}"), number + 1
        for kind, body, part in titled:
            body[part] = shorten(body[part], ending)
        for kind, body, part in titled:
            self.titles[kind].add(body[part].casefold())
        return operations


def contents(operations):
    """Everything a person should know before they add or share this, in words they see on screen."""
    types = {op["key"]: op["definition"] for op in operations if op["op"] == "schema.put_type"}
    queries = {op["key"]: op["definition"] for op in operations if op["op"] == "query.save"}

    def filters(query):
        labels = {f["key"]: f["label"] for f in types[query["type_key"]]["fields"]}
        for rule in query["where"]:
            values = rule["value"] if isinstance(rule["value"], list) else [rule["value"]]
            yield {"field": labels.get(rule["field"], rule["field"]), "values": [str(v) for v in values]}

    return {
        "collections": [
            {
                "name": body["plural"],
                "read": body["policy"]["read"],
                "fields": [{k: f[k] for k in ("label", "kind", "options")} for f in body["fields"]],
            }
            for body in types.values()
        ],
        "pages": [
            {
                "name": op["definition"]["title"],
                "read": op["definition"]["policy"]["read"],
                "text": op["definition"]["description"],
                "blocks": [
                    {
                        "title": block["title"],
                        "kind": block["kind"],
                        "text": block["text"],
                        "filters": [*filters(queries[block["query_key"]])] if block["query_key"] else [],
                    }
                    for block in op["definition"]["components"]
                ],
            }
            for op in operations
            if op["op"] == "ui.put_page"
        ],
        "reminders": [
            {"name": op["definition"]["label"], "collection": types[op["definition"]["type_key"]]["plural"]}
            for op in operations
            if op["op"] == "workflow.put"
        ],
    }


def build(item, household, locale, today, with_samples=False, name=""):
    """Operations ready for the kernel, or a plain refusal when the file does not hold together."""
    try:
        return household.fit(render(item, locale, today, with_samples), name)
    except (ValueError, ValidationError):
        fail("template_invalid", "The parts of this template do not fit together", 422)
