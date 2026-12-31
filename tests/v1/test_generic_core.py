"""The core stays free of any one family's subject, language or server.

Read AGENTS.md before changing this file: it exists to stop single-purpose features.
"""

import json
import re
import subprocess
import unicodedata
from pathlib import Path

import pytest

from household_sdk.contracts import ChangeRequest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
PURPOSES = {path.stem: json.loads(path.read_text()) for path in sorted((HERE / "purposes").glob("*.json"))}
TEMPLATES = [json.loads(path.read_text()) for path in sorted((ROOT / "household/templates").glob("*.json"))]
# Not product features: a scripted test double for running without a model, and the local demo's data.
FIXTURES = ("simulator.py", "seed_demo.py")
CORE = [
    path
    for folder, pattern in (("household", "*.py"), ("household_sdk", "*.py"), ("frontend/src", "*.ts*"))
    for path in sorted((ROOT / folder).rglob(pattern))
    if ".test." not in path.name and "test" not in path.parts and path.name not in FIXTURES
]


def vocabulary():
    """Every property and fixed value a ChangeRequest can contain."""
    words = set()

    def walk(value):
        if isinstance(value, dict):
            for name, schema in value.get("properties", {}).items():
                words.add(name)
                collect(name, schema)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    def collect(name, schema):
        if isinstance(schema, dict):
            words.update(f"{name}={value}" for value in schema.get("enum", []))
            if "const" in schema:
                words.add(f"{name}={schema['const']}")
            for branch in schema.get("anyOf", []):
                collect(name, branch)

    walk(ChangeRequest.model_json_schema())
    return words


def used_by(word):
    name, _, expected = word.partition("=")

    def found(value):
        if isinstance(value, dict):
            return any(
                key == name and (not expected or child == expected) or found(child)
                for key, child in value.items()
            )
        return isinstance(value, list) and any(found(child) for child in value)

    return [
        purpose
        for purpose, spec in PURPOSES.items()
        if found([spec["setup"], [need.get("operations", []) for need in spec["needs"]]])
    ]


def test_every_new_contract_word_serves_two_purposes():
    known = set(json.loads((HERE / "vocabulary.json").read_text()))
    single = {word: used_by(word) for word in vocabulary() - known if len(used_by(word)) < 2}
    assert not single, f"Show each of these in two unrelated purposes, or do not add it: {single}"


def test_planned_words_serve_two_purposes():
    known = vocabulary()
    planned = set()

    def collect(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("op", "kind", "schedule") and isinstance(child, str):
                    planned.add(f"{key}={child}")
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect([need.get("operations", []) for spec in PURPOSES.values() for need in spec["needs"]])
    # config.archive names the kind of thing it removes with ordinary resource words.
    planned -= {"kind=type", "kind=page"}
    single = {word: used_by(word) for word in planned - known if len(used_by(word)) < 2}
    assert not single


@pytest.mark.parametrize("path", CORE, ids=lambda path: str(path.relative_to(ROOT)))
def test_core_has_no_subject_or_language(path):
    text = path.read_text().replace("/api/health", "")  # the uptime check, not a template
    subjects = {
        op["key"]
        for template in TEMPLATES
        for op in template["operations"]
        if op["op"] in ("schema.put_type", "ui.put_page")
    }
    named = {word for word in subjects if re.search(rf"[\"'`/:]{word}[\"'`]", text)}
    assert not named, f"The core names a template's subject: {named}"
    foreign = {c for c in text if ord(c) > 0x24F and unicodedata.category(c).startswith("L")}
    assert not foreign, "Put words people read or say in the locale files, not in code"


def test_locale_files_cover_the_same_groups():
    for folder in ("household/locales", "household/locales/messages"):
        catalogs = {path.name: json.loads(path.read_text()) for path in (ROOT / folder).glob("*.json")}
        for name, catalog in catalogs.items():
            assert catalog.keys() == catalogs["en.json"].keys(), f"{folder}/{name}"


def test_no_installation_is_baked_in():
    # Records of the first private installation. Remove them once their owner agrees.
    history = ("docs/history/", "docs/validation.md")
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, text=True, capture_output=True).stdout
    private = re.compile(
        r"^(?:0|10|127|169\.254|172\.(?:1[6-9]|2\d|3[01])|192\.(?:168|0\.2)|198\.51\.100|203\.0\.113|255)\.|^1\.2\.3\.4$"
    )
    found = {}
    for name in files.splitlines():
        path = ROOT / name
        if not path.is_file() or name.startswith(history) or name.endswith(("lock", "lock.json", ".png")):
            continue
        text = path.read_text(errors="ignore")
        hosts = {
            ip
            for ip in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text)
            if not private.match(ip)
        }
        hosts |= set(re.findall(r"[\w.-]+\.sslip\.io", text))
        if hosts:
            found[name] = hosts
    assert not found
