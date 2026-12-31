import re
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model

from household.kernel import KernelError, describe, undo
from household.models import ChangeSet, Member, Resource
from household.template_catalog import (
    TemplateInput,
    apply_templates,
    catalog,
    template_files,
)
from household.workflows import local_today
from household_sdk.contracts import ICONS, UndoRequest

KEYS = (
    *("tasks", "shopping", "meals", "pantry", "budget", "documents", "health", "birthdays", "garage"),
    *("films", "home_movies"),
)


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
            == getattr(template_files()[key], field)[locale]
        )


def test_catalog_application_and_atomic_undo(owner, another_home):
    result = apply_templates(owner, request(with_samples=True))
    assert len(catalog(owner)["items"]) == len(KEYS)
    assert next(item for item in catalog(owner)["items"] if item["key"] == "shopping")["applied"]
    assert not any(item["applied"] for item in catalog(another_home)["items"])
    undo(
        owner,
        result["changes"][0]["id"],
        UndoRequest(expected_version=1, idempotency_key="undo-shopping-template"),
    )
    assert not Resource.objects.filter(household=owner.household, archived=False).exists()
    assert not next(item for item in catalog(owner)["items"] if item["key"] == "shopping")["applied"]
    # What was undone stays in the history under its own keys, and the template starts again beside it.
    again = apply_templates(owner, request(idempotency_key="different-key", expected_version=2))
    assert again["type_keys"] == ["item_2"] and again["page_keys"] == ["shopping_2"]
    assert Resource.objects.get(kind="page", archived=False).body["title"] == "Shopping list"


def test_everything_at_once_is_one_change_and_a_repeated_request_adds_nothing(owner):
    data = request(list(KEYS), with_samples=True)
    first = apply_templates(owner, data)
    assert len(first["changes"]) == 1 and first["version"] == 1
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
    assert ChangeSet.objects.count() == 1
    undo(owner, first["changes"][0]["id"], UndoRequest(expected_version=1, idempotency_key="undo-everything"))
    assert not Resource.objects.filter(archived=False).exists()


def test_one_bad_part_adds_nothing_at_all(owner):
    files = dict(template_files())
    wrong = {"op": "records.create", "key": "late_row", "type_key": "vehicle", "data": {"name": 123}}
    files["garage"] = files["garage"].model_copy(update={"samples": [*files["garage"].samples, wrong]})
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


def test_a_template_goes_beside_what_is_there_and_never_over_it(owner):
    first = apply_templates(owner, request(["budget"], with_samples=True))
    before = {(r.kind, r.key): r.body for r in Resource.objects.all()}
    named = {"idempotency_key": "budget-for-a-trip", "names": {"budget": "Trip"}, "with_samples": True}
    apply_templates(owner, request(["budget"], expected_version=first["version"], **named))
    apply_templates(owner, request(["budget"], expected_version=2, idempotency_key="a-third-budget"))
    assert {(r.kind, r.key): r.body for r in Resource.objects.filter(version=1)} == before
    titles = list(
        Resource.objects.filter(kind="page").order_by("version").values_list("body__title", flat=True)
    )
    assert titles[1:] == [titles[0] + " · Trip", titles[0] + " 2"]
    # Each copy counts its own entries.
    page = Resource.objects.get(kind="page", key="budget_2").body
    total = next(block for block in page["components"] if block["query_key"])
    assert total["query_key"] == "expense_total_2"
    query = Resource.objects.get(kind="query", key="expense_total_2").body
    assert query["type_key"] == "expense_2"
    assert Resource.objects.get(kind="record", key="sample_expense_2").body["type_key"] == "expense_2"


def test_a_name_has_to_belong_to_a_chosen_template(owner):
    with pytest.raises(KernelError, match="from the catalog"):
        apply_templates(owner, request(["budget"], names={"garage": "Second"}))


def test_icons_match_the_drawings_the_screens_have():
    source = (Path(__file__).parents[1] / "frontend/src/icons.tsx").read_text()
    drawn = source[source.index("export const icons") : source.index("export function PageIcon")]
    assert set(re.findall(r'^  "?([a-z-]+)"?: ', drawn, re.M)) == set(ICONS)
    assert {item.icon for item in template_files().values()} <= set(ICONS)
