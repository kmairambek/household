"""Full HTTP passkey and localization flows through Rust routing and Django CSRF."""

import base64

import httpx
from test_http import create, post, server  # noqa: F401
from test_passkeys import Authenticator


def test_localization_and_passkey_account_flow(server):  # noqa: F811
    with httpx.Client(base_url=server) as client:
        session = client.get("/api/auth/session").json()
        assert "en" in session["config"]["locales"]
        create(client, "identityhttp")
        home_settings = client.get("/api/household/settings").json()
        changed = post(
            client,
            "/api/household/settings",
            {**home_settings, "locale": "ru", "timezone": "Asia/Bishkek", "currency": "KGS"},
        )
        assert changed.status_code == 200, changed.text[:500]
        state = client.get("/api/state").json()
        assert state["household"]["timezone"] == "Asia/Bishkek"
        assert state["household"]["currency"] == "KGS"
        assert client.get("/api/auth/session").json()["resolved_locale"] == "ru"
        preferred = post(client, "/api/account/preferences", {"locale": "en"})
        assert preferred.status_code == 200 and preferred.json()["resolved_locale"] == "en"
        invalid = post(client, "/api/account/preferences", {"locale": "unknown"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_locale"
        assert "locales" in invalid.json()["error"]["params"]

        proof = {"label": "HTTP passkey", "current_password": "Test-only-password-987!"}
        assert client.post("/api/account/passkeys/register/options", json=proof).status_code == 403
        options = post(client, "/api/account/passkeys/register/options", proof)
        assert options.status_code == 200, options.text[:500]
        enrollment = options.json()
        assert enrollment["options"]["authenticatorSelection"]["userVerification"] == "required"
        authenticator = Authenticator()
        response = authenticator.register(enrollment["options"]["challenge"])
        verified = post(
            client,
            "/api/account/passkeys/register/verify",
            {"challenge_id": enrollment["challenge_id"], "credential": response},
        )
        assert verified.status_code == 200, verified.text[:500]
        keys = client.get("/api/account/passkeys").json()["items"]
        assert len(keys) == 1 and keys[0]["label"] == "HTTP passkey"
        assert "public_key" not in keys[0] and "credential_id" not in keys[0]
        key_id = keys[0]["id"]
        handle = enrollment["options"]["user"]["id"]
        handle = base64.urlsafe_b64decode(handle + "=" * (-len(handle) % 4))
        assert post(client, "/api/auth/logout", {}).status_code == 200
        assert client.get("/api/state").status_code == 401
        assert client.post("/api/auth/passkeys/options", json={"username": "identityhttp"}).status_code == 403
        options = post(client, "/api/auth/passkeys/options", {"username": "identityhttp"}).json()
        response = authenticator.authenticate(options["options"]["challenge"], handle)
        signed_in = post(
            client,
            "/api/auth/passkeys/verify",
            {"challenge_id": options["challenge_id"], "credential": response},
        )
        assert signed_in.status_code == 200, signed_in.text[:500]
        assert client.get("/api/account").json()["user"]["username"] == "identityhttp"
        assert client.get("/api/auth/session").json()["resolved_locale"] == "en"
        revoked = post(
            client, f"/api/account/passkeys/{key_id}/revoke", {"current_password": "Test-only-password-987!"}
        )
        assert revoked.status_code == 200
        assert client.get("/api/account/passkeys").json()["items"] == []
        post(client, "/api/auth/logout", {})
        options = post(client, "/api/auth/passkeys/options", {"username": "identityhttp"}).json()
        response = authenticator.authenticate(options["options"]["challenge"], handle, counter=2)
        result = post(
            client,
            "/api/auth/passkeys/verify",
            {"challenge_id": options["challenge_id"], "credential": response},
        )
        assert result.status_code == 401
        assert client.get("/api/state").status_code == 401
