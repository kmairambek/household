"""Real Bolt/CSRF file and CSV endpoints; only the external scanner is stubbed."""

import os
import socketserver
import struct
import threading
from unittest.mock import patch

import httpx
import pytest
from test_http import create, post
from test_http import server as app_server
from test_kernel import make_type, record


class Scanner(socketserver.BaseRequestHandler):
    def exact(self, count):
        output = b""
        while len(output) < count:
            chunk = self.request.recv(count - len(output))
            if not chunk:
                raise EOFError()
            output += chunk
        return output

    def handle(self):
        assert self.exact(10) == b"zINSTREAM\0"
        content = b""
        while size := struct.unpack("!I", self.exact(4))[0]:
            content += self.exact(size)
        self.request.sendall(b"stream: Test FOUND\0" if b"unsafe-test" in content else b"stream: OK\0")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    scanner = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Scanner)
    thread = threading.Thread(target=scanner.serve_forever, daemon=True)
    thread.start()
    directory = tmp_path_factory.mktemp("files")
    try:
        with patch.dict(
            os.environ,
            {
                "ATTACHMENTS_ENABLED": "true",
                "ATTACHMENT_ROOT": str(directory),
                "CLAMAV_HOST": "127.0.0.1",
                "CLAMAV_PORT": str(scanner.server_address[1]),
            },
        ):
            yield from app_server.__wrapped__(tmp_path_factory)
    finally:
        scanner.shutdown()
        scanner.server_close()
        thread.join(timeout=3)


def test_data_csv_search_and_file_flow_over_real_http(server):
    with httpx.Client(base_url=server) as client, httpx.Client(base_url=server) as other:
        create(client, "dataowner")
        create(other, "dataneighbor")
        result = post(
            client,
            "/api/changes",
            {
                "expected_version": 0,
                "idempotency_key": "http-data-schema",
                "summary": "Test records",
                "operations": [make_type(), record()],
            },
        )
        assert result.status_code == 200, result.text
        assert client.get("/api/records/first").json()["record"]["key"] == "first"
        assert other.get("/api/records/first").status_code == 404
        imported = post(
            client,
            "/api/data/import",
            {
                "type_key": "note",
                "csv": "title\nМолоко",
                "expected_version": 1,
                "idempotency_key": "http-import-key",
            },
        )
        assert imported.status_code == 200, imported.text
        assert (
            post(client, "/api/search", {"text": "молоко"}).json()["items"][0]["record"]["body"]["data"][
                "title"
            ]
            == "Молоко"
        )
        assert post(client, "/api/data/export", {"type_key": "note"}).json()["total"] == 2
        headers = {
            "X-CSRFToken": client.cookies.get("csrftoken"),
            "Origin": server,
            "Content-Type": "application/octet-stream",
            "X-File-Name": "test.txt",
            "X-Expected-Version": "2",
            "X-Idempotency-Key": "http-upload-key",
        }
        path = "/api/records/first/attachments"
        content = b"clean file\n" * 30000
        assert client.post(path, content=content).status_code == 403
        result = client.post(path, content=content, headers={**headers, "Origin": "https://evil.invalid"})
        assert result.status_code == 403
        result = client.post(path, content=content, headers=headers)
        assert result.status_code == 200, result.text
        key = result.json()["attachment"]["key"]
        assert client.post(path, content=content, headers=headers).json() == result.json()
        download = client.get(f"/api/attachments/{key}/download")
        assert download.content == content
        assert download.headers["cache-control"] == "no-store"
        assert download.headers["content-type"] == "application/octet-stream"
        assert "filename*=UTF-8''test.txt" in download.headers["content-disposition"]
        assert other.get(f"/api/attachments/{key}/download").status_code == 404
        assert len(client.get(path).json()["items"]) == 1
        assert all(item["kind"] != "attachment" for item in client.get("/api/state").json()["resources"])
        unsafe = client.post(
            path,
            content=b"unsafe-test",
            headers={**headers, "X-Expected-Version": "3", "X-Idempotency-Key": "unsafe-upload-key"},
        )
        assert unsafe.status_code == 422, unsafe.text
        assert unsafe.json()["error"]["code"] == "file_unsafe"
        assert client.get("/api/state").json()["household"]["version"] == 3
        assert client.post(path, content=b"x" * (5 * 1024 * 1024 + 1), headers=headers).status_code == 413
        archived = post(
            client,
            f"/api/attachments/{key}/archive",
            {"expected_version": 3, "idempotency_key": "archive-upload-key"},
        )
        assert archived.status_code == 200, archived.text
        assert client.get(f"/api/attachments/{key}/download").status_code == 404
        assert (
            post(
                client,
                f"/api/changes/{archived.json()['id']}/undo",
                {"expected_version": 4, "idempotency_key": "undo-upload-key"},
            ).status_code
            == 200
        )
        assert client.get(f"/api/attachments/{key}/download").content == content


def test_removed_items_over_real_http_stay_inside_their_household(server):
    with httpx.Client(base_url=server) as client, httpx.Client(base_url=server) as other:
        assert client.get("/api/archive").status_code == 401
        create(client, "archiveowner")
        create(other, "archiveneighbor")
        change = {"expected_version": 0, "idempotency_key": "archive-make", "summary": "Make"}
        made = post(client, "/api/changes", {**change, "operations": [make_type(), record()]})
        assert made.status_code == 200, made.text
        gone = {"expected_version": 1, "idempotency_key": "archive-gone", "summary": "Remove"}
        archive = {"op": "config.archive", "kind": "type", "key": "note"}
        assert post(client, "/api/changes", {**gone, "operations": [archive]}).status_code == 200
        items = client.get("/api/archive").json()["items"]
        assert [(item["kind"], item["label"]) for item in items] == [("type", "Notes")]
        assert other.get("/api/archive").json()["items"] == []
        back = {"expected_version": 2, "idempotency_key": "archive-back", "summary": "Restore"}
        restore = {"op": "config.restore", "kind": "type", "key": "note"}
        denied = {**back, "expected_version": 0, "operations": [restore]}
        assert post(other, "/api/changes", denied).status_code == 404
        assert post(client, "/api/changes", {**back, "operations": [restore]}).status_code == 200
        assert post(client, "/api/query", {"type_key": "note"}).json()["total"] == 1
