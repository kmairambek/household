from datetime import date

import httpx
import pytest
from django.contrib.auth import get_user_model
from pydantic import ValidationError
from test_http import create, post, server  # noqa: F401
from test_workflows import seed

from household.kernel import KernelError, describe, execute
from household.models import Member, Resource
from household.simulator import simulate
from household.workflows import notifications, run_for_member
from household_sdk.contracts import ChangeRequest, Component, SetTheme, WorkflowDef


def change(owner, ops, key="agenda-change", version=1):
    return execute(
        owner,
        ChangeRequest.model_validate(
            {
                "expected_version": version,
                "idempotency_key": key,
                "summary": "Configure agenda",
                "operations": ops,
            }
        ),
    )


def test_yearly_workflow_crosses_new_year_and_repeats(owner):
    seed(owner, schedule="yearly", days_before=7)
    change(owner, [{"op": "records.update", "key": "row_0", "data": {"due__date": "2000-01-01"}}])
    assert run_for_member(owner, date(2026, 12, 25)) == 1
    assert run_for_member(owner, date(2026, 12, 29)) == 0
    assert run_for_member(owner, date(2027, 12, 25)) == 1
    assert {item["due"] for item in notifications(owner)} == {"2027-01-01", "2028-01-01"}
    change(
        owner,
        [{"op": "records.update", "key": "row_0", "data": {"due__date": "2000-02-01"}}],
        key="move-birthday",
        version=2,
    )
    assert notifications(owner) == []


def test_yearly_leap_day_matches_agenda_semantics(owner):
    seed(owner, schedule="yearly")
    change(owner, [{"op": "records.update", "key": "row_0", "data": {"due__date": "2000-02-29"}}])
    assert run_for_member(owner, date(2027, 2, 27)) == 0
    assert run_for_member(owner, date(2027, 2, 28)) == 1
    assert run_for_member(owner, date(2028, 2, 28)) == 0
    assert run_for_member(owner, date(2028, 2, 29)) == 1
    assert {item["due"] for item in notifications(owner)} == {"2027-02-28", "2028-02-29"}


def test_agenda_date_binding_and_hidden_date_permissions(owner):
    seed(owner)
    page = {
        "op": "ui.put_page",
        "key": "schedule",
        "definition": {
            "title": "Schedule",
            "components": [
                {
                    "key": "agenda",
                    "kind": "agenda",
                    "title": "Coming up",
                    "type_key": "item",
                    "fields": ["title", "due__date"],
                }
            ],
        },
    }
    with pytest.raises(KernelError) as error:
        change(owner, [page])
    assert error.value.code == "invalid_page"
    page["definition"]["components"][0]["fields"] = ["due__date", "title"]
    change(owner, [page])
    member = Member.objects.create(
        household=owner.household, user=get_user_model().objects.create_user("agenda-viewer"), role="viewer"
    )
    typ = Resource.objects.get(kind="type", key="item")
    typ.body["fields"][1]["read"] = "adults"
    typ.save()
    assert next(r for r in describe(member)["resources"] if r["kind"] == "page")["body"]["components"] == []


def test_agenda_rejects_aggregate_query(owner):
    seed(owner)
    with pytest.raises(KernelError) as error:
        change(
            owner,
            [
                {
                    "op": "query.save",
                    "key": "count",
                    "definition": {"type_key": "item", "aggregate": "count"},
                },
                {
                    "op": "ui.put_page",
                    "key": "schedule",
                    "definition": {
                        "title": "Schedule",
                        "components": [
                            {
                                "key": "agenda",
                                "kind": "agenda",
                                "title": "Coming up",
                                "query_key": "count",
                                "fields": ["due__date"],
                            }
                        ],
                    },
                },
            ],
        )
    assert error.value.code == "invalid_page"
    assert not Resource.objects.filter(kind="query").exists()


@pytest.mark.parametrize(
    "definition",
    [
        {"schedule": "yearly", "offset_days": 1, "date_field": "birthday"},
        {"schedule": "yearly"},
        {"schedule": "yearly", "date_field": "birthday", "weekdays": [1]},
    ],
)
def test_invalid_yearly_schedules_fail_closed(definition):
    with pytest.raises(ValidationError):
        WorkflowDef.model_validate({"label": "Birthday", "type_key": "person", **definition})


def test_agenda_requires_first_field_and_yearly_only_on_agenda():
    with pytest.raises(ValidationError):
        Component(key="upcoming", kind="agenda", title="Upcoming", type_key="item")
    with pytest.raises(ValidationError):
        Component(key="upcoming", kind="table", title="Upcoming", type_key="item", date_mode="yearly")


@pytest.mark.parametrize(
    "accent", ["teal", "blue", "violet", "forest", "ocean", "sunset", "plum", "slate", "telegram"]
)
def test_simulator_theme_accents_preserve_other_settings(accent):
    context = {
        "resources": [
            {
                "kind": "theme",
                "key": "theme",
                "body": {"scheme": "dark", "accent": "teal", "density": "compact"},
            }
        ]
    }
    plan = simulate(f"Set the {accent} accent theme", "theme-test", context, lambda _: None)
    operation = SetTheme.model_validate(plan["operations"][0])
    assert operation.scheme == "dark" and operation.accent == accent and operation.density == "compact"


def test_russian_simulator_theme_and_read_question_guard():
    context = {"resources": []}
    plan = simulate("Установи автоматическую тему океан", "theme-test", context, lambda _: None, locale="ru")
    assert plan["operations"][0]["scheme"] == "auto" and plan["operations"][0]["accent"] == "ocean"
    assert (
        simulate("Какая тема океан?", "theme-test", context, lambda _: None, locale="ru")["operations"] == []
    )


def test_personal_theme_partial_update_and_template_http_flow(server):  # noqa: F811
    with httpx.Client(base_url=server) as client:
        create(client, "template-theme-owner")
        assert post(client, "/api/account/preferences", {"locale": "ru"}).status_code == 200
        preference = post(client, "/api/account/preferences", {"theme_scheme": "auto"})
        assert preference.status_code == 200 and preference.json()["locale"] == "ru"
        assert client.get("/api/account").json()["preferences"]["theme_scheme"] == "auto"
        assert client.get("/api/auth/session").json()["preferences"]["theme_scheme"] == "auto"
        assert post(client, "/api/account/preferences", {"theme_scheme": "javascript:bad"}).status_code == 422
        catalog = client.get("/api/templates")
        assert catalog.status_code == 200 and len(catalog.json()["items"]) == 11
        data = {
            "keys": ["shopping", "birthdays"],
            "expected_version": 0,
            "idempotency_key": "http-template-apply",
            "with_samples": True,
        }
        applied = post(client, "/api/templates/apply", data)
        assert applied.status_code == 200, applied.text
        assert post(client, "/api/templates/apply", data).json() == applied.json()
        assert set(applied.json()["page_keys"]) == {"shopping", "birthdays"}
        assert post(client, "/api/account/preferences", {"locale": "en"}).json()["theme_scheme"] == "auto"
