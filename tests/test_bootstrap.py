from io import StringIO


def test_owner_bootstrap_honors_installation_defaults(db, settings, monkeypatch):
    from django.core.management import call_command

    from household.models import Member

    settings.HOUSEHOLD_DEFAULT_LOCALE = "ru"
    settings.HOUSEHOLD_DEFAULT_TIMEZONE = "Asia/Bishkek"
    settings.HOUSEHOLD_DEFAULT_CURRENCY = "KGS"
    password = "Fixture-Long-Secret-2938475!"
    monkeypatch.setattr("sys.stdin", StringIO(password + "\n"))
    output = StringIO()
    call_command(
        "bootstrap_household",
        username="first-owner",
        name="Owner",
        household="Family",
        password_stdin=True,
        stdout=output,
    )
    member = Member.objects.select_related("household", "user").get(user__username="first-owner")
    assert member.role == "owner" and member.user.check_password(password)
    assert (member.household.locale, member.household.timezone, member.household.currency) == (
        "ru",
        "Asia/Bishkek",
        "KGS",
    )
    assert password not in output.getvalue()
