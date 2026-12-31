"""End-to-end account onboarding and multiple browser/device sessions through Bolt."""

import httpx
from test_http import create, post, server  # noqa: F401

from tests.sample_space import SAMPLE


def test_account_household_invitation_and_device_lifecycle(server):  # noqa: F811
    with (
        httpx.Client(base_url=server) as owner,
        httpx.Client(base_url=server) as family,
        httpx.Client(base_url=server) as device,
    ):
        create(owner, "accountowner")
        account = owner.get("/api/account").json()
        first_home = account["active_household_id"]
        owner_id = account["households"][0]["member_id"]
        assert (
            post(
                owner, f"/api/household/members/{owner_id}", {"role": "adult", "is_active": True}
            ).status_code
            == 409
        )
        assert post(owner, "/api/household/invites", {"role": "owner"}).status_code == 422
        invitation = post(owner, "/api/household/invites", {"role": "adult"})
        assert invitation.status_code == 200, invitation.text[:500]
        token = invitation.json()["token"]
        listed_invite = owner.get("/api/household/invites").json()["items"][0]
        assert "token" not in listed_invite and "key_hash" not in listed_invite
        family.get("/api/auth/session")
        joined = post(
            family,
            "/api/auth/register",
            {
                "username": "accountfamily",
                "password": "Test-only-password-987!",
                "name": "Family",
                "invite_token": token,
            },
        )
        assert joined.status_code == 200, joined.text[:500]
        assert family.get("/api/account").json()["active_household_id"] == first_home
        assert post(family, "/api/household/invites", {"role": "member"}).status_code == 403
        assert post(family, "/api/invites/accept", {"token": token}).status_code == 400
        assert len(owner.get("/api/household/members").json()["items"]) == 2
        created = post(owner, "/api/households", {"name": "Second home"})
        assert created.status_code == 200, created.text[:500]
        second_home = created.json()["active_household_id"]
        assert second_home != first_home and len(created.json()["households"]) == 2
        assert post(family, "/api/households/switch", {"household_id": second_home}).status_code == 404
        owner.headers["X-Household-ID"] = first_home
        assert owner.get("/api/state").status_code == 409
        assert (
            post(owner, "/api/templates/apply", {**SAMPLE, "idempotency_key": "stale-household"}).status_code
            == 409
        )
        owner.headers.pop("X-Household-ID")
        issued = post(
            owner,
            "/api/household/tokens",
            {"label": "Read integration", "scopes": ["read"], "expires_days": 7},
        )
        assert issued.status_code == 200, issued.text[:500]
        assert issued.json()["token"].startswith("hh_")
        token_id = issued.json()["id"]
        listed = owner.get("/api/household/tokens").json()["items"][0]
        assert "token" not in listed and "key_hash" not in listed
        post(owner, "/api/households/switch", {"household_id": first_home})
        assert post(owner, f"/api/household/tokens/{token_id}/revoke", {}).status_code == 404
        post(owner, "/api/households/switch", {"household_id": second_home})
        assert post(owner, f"/api/household/tokens/{token_id}/revoke", {}).status_code == 200

        device.get("/api/auth/session")
        assert (
            post(
                device, "/api/auth/login", {"username": "accountowner", "password": "Test-only-password-987!"}
            ).status_code
            == 200
        )
        sessions = owner.get("/api/account/sessions").json()["items"]
        assert len(sessions) == 2
        remote = next(item for item in sessions if not item["current"])
        assert post(owner, f"/api/account/sessions/{remote['id']}/revoke", {}).status_code == 200
        assert device.get("/api/state").status_code == 401
        assert (
            post(
                device, "/api/auth/login", {"username": "accountowner", "password": "Test-only-password-987!"}
            ).status_code
            == 200
        )
        changed = post(
            owner,
            "/api/account/password",
            {
                "current_password": "Test-only-password-987!",
                "new_password": "Changed-test-only-passphrase-398!",
            },
        )
        assert changed.status_code == 200, changed.text[:500]
        assert owner.get("/api/state").status_code == 200
        assert device.get("/api/state").status_code == 401
        assert len(owner.get("/api/account/sessions").json()["items"]) == 1

        post(owner, "/api/households/switch", {"household_id": first_home})
        family_id = family.get("/api/account").json()["households"][0]["member_id"]
        assert (
            post(
                owner, f"/api/household/members/{family_id}", {"role": "adult", "is_active": False}
            ).status_code
            == 200
        )
        assert family.get("/api/state").status_code == 403
        assert family.get("/api/auth/session").json()["needs_household"] is True
        assert family.get("/api/account").json()["households"] == []
        assert post(family, "/api/households", {"name": "Family's new home"}).status_code == 200
        assert family.get("/api/state").status_code == 200
