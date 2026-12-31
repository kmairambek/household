"""A new installation becomes somebody's with the code from its log, exactly once."""

from importlib import import_module
from types import SimpleNamespace

import httpx
import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import connection
from django.utils import timezone
from test_http import post, server  # noqa: F401
from test_kernel import member

from household import first_visit
from household.kernel import KernelError
from household.localization import HomeChoices
from household.models import Household, Member

PERSON = {
    "username": "first",
    "password": "Fixture-long-password-1!",
    "name": "Ann",
    "household_name": "Home",
}


def test_the_code_is_said_once_and_only_while_nobody_has_an_account(db, settings, capsys, monkeypatch):
    settings.HOUSEHOLD_REGISTRATION = False
    monkeypatch.setattr(first_visit, "_said", False)
    assert first_visit.needed()
    first_visit.announce()
    first_visit.announce()
    assert capsys.readouterr().err.count(first_visit.code()) == 1
    settings.HOUSEHOLD_REGISTRATION = True
    assert not first_visit.needed()
    settings.HOUSEHOLD_REGISTRATION = False
    get_user_model().objects.create_user("someone")
    assert not first_visit.needed()
    with pytest.raises(KernelError) as error:
        first_visit.claim()
    assert error.value.code == "registration_closed"


def test_a_starting_server_says_the_code_without_a_visitor(db, settings, capsys, monkeypatch):
    settings.HOUSEHOLD_REGISTRATION = False
    monkeypatch.setattr(first_visit, "_said", False)
    monkeypatch.setattr(first_visit, "_greeted", False)
    first_visit.greet()
    first_visit.greet()
    assert capsys.readouterr().err.count(first_visit.code()) == 1
    monkeypatch.setattr(first_visit, "_said", False)
    monkeypatch.setattr(first_visit, "_greeted", False)
    get_user_model().objects.create_user("someone")
    first_visit.greet()
    assert not capsys.readouterr().err


def test_the_code_may_be_typed_carelessly_but_not_guessed(settings):
    code = first_visit.code()
    assert len(code) == 14 and code == first_visit.code()
    first_visit.check(code)
    first_visit.check(f" {code.lower().replace('-', ' ')} ")
    for wrong in (None, "", code[:-1], code + "A", "ÄÖÜ"):
        with pytest.raises(KernelError) as error:
            first_visit.check(wrong)
        assert error.value.code == "setup_code"
    settings.SECRET_KEY = settings.SECRET_KEY + "another installation"
    assert first_visit.code() != code


def test_a_new_household_uses_what_was_chosen_and_the_defaults_for_the_rest(settings):
    settings.HOUSEHOLD_LOCALES = ["en", "ru"]
    settings.HOUSEHOLD_DEFAULT_CURRENCY = "EUR"
    chosen = HomeChoices(locale="ru", timezone="Asia/Bishkek").basics()
    assert chosen == {"locale": "ru", "timezone": "Asia/Bishkek", "currency": "EUR"}
    for wrong in ({"locale": "xx"}, {"timezone": "Mars/Base"}, {"currency": "ABC"}):
        with pytest.raises(KernelError):
            HomeChoices(**wrong).basics()


@pytest.mark.parametrize("server", [{"HOUSEHOLD_REGISTRATION": "false"}], indirect=True)
def test_the_first_person_sets_the_app_up_in_the_browser(server):  # noqa: F811
    def register(client, **data):
        client.get("/api/auth/session")
        return post(client, "/api/auth/register", {**PERSON, **data})

    with httpx.Client(base_url=server) as client, httpx.Client(base_url=server) as stranger:
        assert client.get("/api/auth/session").json()["first_visit"] is True
        log = server.log.read_text()
        code = log.split("Its setup code is ")[1][:14]
        assert log.count("Its setup code is") == 1
        assert register(client).json()["error"]["code"] == "setup_code"
        assert register(client, setup_code="AAAA-BBBB-CCCC").status_code == 403
        choices = {"timezone": "Asia/Bishkek", "currency": "KGS", "locale": "ru"}
        done = register(client, setup_code=code.lower(), **choices)
        assert done.status_code == 200, done.text
        state = client.get("/api/state").json()
        assert state["household"]["timezone"] == "Asia/Bishkek" and state["household"]["currency"] == "KGS"
        assert state["member"]["role"] == "owner"
        assert client.get("/api/account").json()["user"]["operator"] is True

        assert stranger.get("/api/auth/session").json()["first_visit"] is False
        late = register(stranger, username="second", setup_code=code)
        assert late.json()["error"]["code"] == "registration_closed"

        shown = client.get("/api/installation")
        assert shown.status_code == 200, shown.text
        assert shown.json()["households"] == shown.json()["people"] == 1
        assert "Home" not in shown.text and "Ann" not in shown.text
        assert stranger.get("/api/installation").status_code == 401


def test_the_command_line_makes_and_removes_operators(owner):
    def operator():
        owner.user.refresh_from_db()
        return owner.user.is_staff

    call_command("operator", owner.user.username)
    assert operator()
    call_command("operator", owner.user.username, remove=True)
    assert not operator()
    with pytest.raises(CommandError):
        call_command("operator", "nobody")


@pytest.mark.parametrize("homes,deleted", [(1, False), (2, False), (2, True)])
def test_an_upgrade_makes_the_owners_of_a_single_household_operators(owner, homes, deleted):
    adult = member(owner, "adult")
    if homes == 2:
        other = Household.objects.create(name="Other", deleted_at=timezone.now() if deleted else None)
        Member.objects.create(household=other, user=get_user_model().objects.create_user("o"), role="owner")
    migration = import_module("household.migrations.0019_first_operator")
    migration.forwards(apps, SimpleNamespace(connection=connection))
    staff = set(get_user_model().objects.filter(is_staff=True).values_list("pk", flat=True))
    assert staff == ({owner.user_id} if homes == 1 or deleted else set())
    assert adult.user_id not in staff
