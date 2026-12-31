"""Lifecycle routes through real Bolt/Django sessions, CSRF and ZIP streaming."""

import io
import json
import zipfile

import httpx
from test_http import create, post, server  # noqa: F401

from tests.sample_space import SAMPLE


def test_real_http_export_soft_delete_restore_and_account_erasure(server):  # noqa: F811
    password = "Test-only-password-987!"
    with (
        httpx.Client(base_url=server) as owner,
        httpx.Client(base_url=server) as family,
        httpx.Client(base_url=server) as device,
    ):
        create(owner, "lifecycleowner")
        create(family, "lifecyclefamily")
        home = owner.get("/api/account").json()["active_household_id"]
        device.get("/api/auth/session")
        assert (
            post(device, "/api/auth/login", {"username": "lifecycleowner", "password": password}).status_code
            == 200
        )
        assert (
            post(owner, "/api/templates/apply", {**SAMPLE, "idempotency_key": "lifecycle-seed"}).status_code
            == 200
        )
        download = owner.get("/api/account/export")
        assert download.status_code == 200, download.text[:100] if download.status_code != 200 else ""
        assert download.headers["content-type"].startswith("application/zip")
        assert download.headers["cache-control"] == "no-store"
        assert "attachment" in download.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
            snapshot = json.loads(archive.read(f"household-{home}.json"))
        assert snapshot["records"]["vehicle"]["rows"][0]["body"]["data"]["name"] == "Toyota"
        assert len(snapshot["receipts"]) == 1
        assert owner.get("/api/account/export").status_code == 429
        assert family.get("/api/account/export").status_code == 200
        invitation = post(owner, "/api/household/invites", {"role": "adult"}).json()["token"]
        assert post(family, "/api/invites/accept", {"token": invitation}).status_code == 200
        family_id = next(
            item["member_id"]
            for item in family.get("/api/account").json()["households"]
            if item["id"] == home
        )
        token = post(owner, "/api/household/tokens", {"label": "Old client", "scopes": ["read"]}).json()[
            "token"
        ]
        assert (
            httpx.get(
                server + "/api/integration/v1/state", headers={"Authorization": "Bearer " + token}
            ).status_code
            == 200
        )
        deletion = {"current_password": password, "name": "lifecycleowner home"}
        assert owner.post("/api/household/delete", json=deletion).status_code == 403
        assert post(owner, "/api/household/delete", {**deletion, "name": "wrong"}).status_code == 400
        assert (
            post(owner, "/api/household/delete", {**deletion, "current_password": "wrong"}).status_code == 400
        )
        assert post(owner, "/api/household/delete", deletion).status_code == 200
        assert device.get("/api/state").status_code == 403
        assert (
            httpx.get(
                server + "/api/integration/v1/state", headers={"Authorization": "Bearer " + token}
            ).status_code
            == 401
        )
        account = owner.get("/api/account").json()
        assert account["households"] == []
        assert account["deleted_households"][0]["id"] == home
        assert owner.get("/api/auth/session").json()["needs_household"] is True
        assert family.get("/api/account").json()["deleted_households"] == []
        assert (
            post(
                family, "/api/household/restore", {"household_id": home, "current_password": password}
            ).status_code
            == 404
        )
        assert (
            post(
                owner, "/api/household/restore", {"household_id": home, "current_password": password}
            ).status_code
            == 200
        )
        assert device.get("/api/state").status_code == 200
        assert post(owner, "/api/account/delete", {"current_password": password}).status_code == 409
        assert (
            post(
                owner, f"/api/household/members/{family_id}", {"role": "owner", "is_active": True}
            ).status_code
            == 200
        )
        assert owner.post("/api/account/delete", json={"current_password": password}).status_code == 403
        deleted = post(owner, "/api/account/delete", {"current_password": password})
        assert deleted.status_code == 200, deleted.text[:500]
        assert deleted.json() == {"ok": True, "signed_out": True}
        assert device.get("/api/state").status_code == 401
        assert owner.get("/api/account").status_code == 401
        owner.get("/api/auth/session")
        assert (
            post(owner, "/api/auth/login", {"username": "lifecycleowner", "password": password}).status_code
            == 401
        )
        assert post(family, "/api/households/switch", {"household_id": home}).status_code == 200
        assert family.get("/api/state").status_code == 200
