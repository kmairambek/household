"""Session-authenticated HTTP SDK for scripts and agent adapters."""

import httpx

from .contracts import ChangeRequest, Query, UndoRequest


class HouseholdAPIError(httpx.HTTPStatusError):
    """An HTTP error with the kernel's safe, structured explanation."""

    def __init__(self, response):
        try:
            error = response.json().get("error", {})
        except ValueError:
            error = {}
        self.code = error.get("code", "http_error")
        self.params = error.get("params", {})
        message = error.get("message", f"Household request failed ({response.status_code})")
        super().__init__(f"{self.code}: {message}", request=response.request, response=response)


class HouseholdClient:
    def __init__(self, base_url: str, *, token: str | None = None):
        self.token = token
        self.prefix = "/api/integration/v1" if token else "/api"
        self.http = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=180, follow_redirects=False, trust_env=False
        )

    def close(self):
        self.http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _request(self, method, path, data=None):
        headers = {}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        token = self.http.cookies.get("csrftoken")
        if token:
            headers["X-CSRFToken"] = token
        headers["Origin"] = str(self.http.base_url).rstrip("/")
        response = self.http.request(method, path, json=data, headers=headers)
        if not response.is_success:
            raise HouseholdAPIError(response)
        return response.json()

    def login(self, username, password):
        if self.token:
            raise ValueError("Token clients do not use account passwords")
        self._request("GET", "/api/auth/session")
        return self._request("POST", "/api/auth/login", {"username": username, "password": password})

    def describe(self):
        return self._request("GET", self.prefix + "/state")

    def apply(self, change: ChangeRequest):
        return self._request("POST", self.prefix + "/changes", change.model_dump())

    def query(self, query: Query):
        return self._request("POST", self.prefix + "/query", query.model_dump())

    def undo(self, change_id: str, request: UndoRequest):
        return self._request("POST", self.prefix + f"/changes/{change_id}/undo", request.model_dump())
