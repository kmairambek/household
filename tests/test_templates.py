import copy
import re
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model

from household.kernel import KernelError, describe, execute, undo
from household.models import ChangeSet, Member, Resource
from household.template_catalog import (
    TemplateInput,
    apply_templates,
    catalog,
    render_template,
    template_files,
)
from household.workflows import local_today
from household_sdk.contracts import ICONS, ChangeRequest, UndoRequest

KEYS = ("tasks", "shopping", "meals", "pantry", "budget", "documents", "health", "birthdays", "garage")


def request(keys=None, **kwargs):
    return TemplateInput.model_validate(
        {
            "keys": keys or ["shopping"],
            "expected_version": 0,
            "idempotency_key": "template-test-request",
            **kwargs,
        }
    )


@pytest.mark.parametrize("locale", ["en", "ru"])
@pytest.mark.parametrize("key", KEYS)
def test_every_template_localizes_and_executes_with_samples(owner, key, locale):
    result = apply_templates(owner, request([key], with_samples=True), locale)
    assert result["applied_keys"] == [key]
    assert result["version"] == 1
    assert result["changes"][0]["source"] == "template"
    state = describe(owner)
    assert set(result["type_keys"]) <= {r["key"] for r in state["resources"] if r["kind"] == "type"}
    assert set(result["page_keys"]) <= {r["key"] for r in state["resources"] if r["kind"] == "page"}
    assert Resource.objects.filter(kind="record", archived=False).exists()
    assert "$t:" not in str(list(Resource.objects.values_list("body", flat=True)))
    for field in ("label", "description"):
        assert (
            next(item for item in catalog(owner, locale)["items"] if item["key"] == key)[field]
            == template_files()[key][field][locale]
        )


def test_catalog_application_and_atomic_undo(owner, another_home):
    result = apply_templates(owner, request(with_samples=True))
    assert len(catalog(owner)["items"]) == 9
    assert next(item for item in catalog(owner)["items"] if item["key"] == "shopping")["applied"]
    assert not any(item["applied"] for item in catalog(another_home)["items"])
    undo(
        owner,
        result["changes"][0]["id"],
        UndoRequest(expected_version=1, idempotency_key="undo-shopping-template"),
    )
    assert not Resource.objects.filter(household=owner.household, archived=False).exists()
    # Undo keeps tombstones: the gallery does not overwrite those definitions.
    with pytest.raises(KernelError) as error:
        apply_templates(owner, request(idempotency_key="different-key"))
    assert error.value.code == "template_conflict"


def test_multi_batch_replay_and_changed_request_conflict(owner):
    data = request(list(KEYS), with_samples=True)
    first = apply_templates(owner, data)
    assert len(first["changes"]) >= 2
    count = Resource.objects.count()
    with patch(
        "household.template_catalog.local_today",
        return_value=local_today(owner.household) + timedelta(days=1),
    ):
        assert apply_templates(owner, data) == first
    assert Resource.objects.count() == count
    with pytest.raises(KernelError) as error:
        apply_templates(owner, data.model_copy(update={"keys": list(KEYS[:-1])}))
    assert error.value.code == "idempotency_conflict"
    assert ChangeSet.objects.count() == len(first["changes"])


def test_later_batch_failure_rolls_back_every_template(owner):
    files = copy.deepcopy(template_files())
    files["garage"]["samples"].append(
        {"op": "records.create", "key": "invalid_late_row", "type_key": "vehicle", "data": {"name": 123}}
    )
    with patch("household.template_catalog.template_files", return_value=files), pytest.raises(KernelError):
        apply_templates(owner, request(list(KEYS), with_samples=True))
    assert Resource.objects.count() == 0 and ChangeSet.objects.count() == 0
    owner.household.refresh_from_db()
    assert owner.household.version == 0


@pytest.mark.parametrize("role", ["member", "viewer"])
def test_non_adult_cannot_apply_template(owner, role):
    member = Member.objects.create(
        household=owner.household, user=get_user_model().objects.create_user("template-member"), role=role
    )
    with pytest.raises(KernelError) as error:
        apply_templates(member, request())
    assert error.value.code == "forbidden"
    assert not Resource.objects.exists()


def test_template_does_not_overwrite_existing_schema(owner):
    existing = render_template(template_files()["shopping"], "en", date(2026, 9, 6))[0]
    existing["definition"]["label"] = "Custom household name"
    execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": 0,
                "idempotency_key": "existing-household-type",
                "summary": "Existing schema",
                "operations": [existing],
            }
        ),
    )
    with pytest.raises(KernelError) as error:
        apply_templates(
            owner,
            TemplateInput(keys=["shopping"], expected_version=1, idempotency_key="new-template-request"),
        )
    assert error.value.code == "template_conflict"
    assert Resource.objects.get(kind="type").body["label"] == "Custom household name"
    assert not Resource.objects.filter(kind="page").exists()


def test_multi_batch_template_undo_restores_empty_household(owner):
    result = apply_templates(owner, request(list(KEYS), with_samples=True))
    version = result["version"]
    for index, receipt in enumerate(reversed(result["changes"])):
        undone = undo(
            owner,
            receipt["id"],
            UndoRequest(expected_version=version, idempotency_key=f"undo-all-templates-{index}"),
        )
        version = undone["version"]
    assert not Resource.objects.filter(archived=False).exists()


def test_icons_match_the_drawings_the_screens_have():
    source = (Path(__file__).parents[1] / "frontend/src/icons.tsx").read_text()
    drawn = source[source.index("export const icons") : source.index("export function PageIcon")]
    assert set(re.findall(r'^  "?([a-z-]+)"?: ', drawn, re.M)) == set(ICONS)
    assert {item["icon"] for item in template_files().values()} <= set(ICONS)
