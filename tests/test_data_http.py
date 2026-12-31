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
def server(request, tmp_path_factory):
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
            yield from app_server.__wrapped__(request, tmp_path_factory)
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
        headers = {"X-CSRFToken": client.cookies.get("csrftoken"), "Origin": server}
        content = b"clean file\n" * 600_000
        wanted = {
            "filename": "Письмо.txt",
            "size": len(content),
            "record_key": "first",
            "idempotency_key": "http-upload-key",
        }
        begun = post(client, "/api/files/uploads", wanted).json()
        path = f"/api/files/uploads/{begun['id']}"
        size = begun["part_bytes"]

        def send(offset, part, **more):
            sent = {**headers, "X-Upload-Offset": str(offset), **more}
            return client.post(f"{path}/parts", content=part, headers=sent)

        assert client.post(f"{path}/parts", content=b"x").status_code == 403
        assert send(0, content[:size], Origin="https://evil.invalid").status_code == 403
        assert send(0, content[:size]).json() == {"received": size}
        assert post(client, "/api/files/uploads", wanted).json()["received"] == size
        assert send(0, content[:size]).json()["error"]["params"] == {"received": size}
        assert send(size, content[size:]).status_code == 200
        done = post(client, f"{path}/finish", {})
        assert done.status_code == 200, done.text
        assert post(client, f"{path}/finish", {}).json() == done.json()
        key = done.json()["file"]["key"]
        attach = {"op": "files.attach", "key": key, "upload_id": done.json()["id"]}
        change = {"expected_version": 2, "idempotency_key": "http-attach", "summary": "File"}
        assert post(client, "/api/changes", {**change, "operations": [attach]}).status_code == 200

        download = client.get(f"/api/files/{key}/download")
        assert download.content == content
        assert download.headers["cache-control"] == "private, no-cache"
        assert download.headers["content-type"] == "application/octet-stream"
        assert "filename*=UTF-8''%D0%9F" in download.headers["content-disposition"]
        shown = client.get(f"/api/files/{key}/view", headers={"Range": "bytes=6-9"})
        assert (shown.status_code, shown.content) == (206, b"file")
        assert shown.headers["content-range"] == f"bytes 6-9/{len(content)}"
        assert shown.headers["x-frame-options"] == "SAMEORIGIN"
        assert shown.headers["x-content-type-options"] == "nosniff"
        seen = client.get(f"/api/files/{key}/view", headers={"If-None-Match": shown.headers["etag"]})
        assert (seen.status_code, seen.content) == (304, b"")
        assert client.get(f"/api/files/{key}/other").status_code == 404
        assert other.get(f"/api/files/{key}/download").status_code == 404
        assert len(client.get("/api/records/first/attachments").json()["items"]) == 1
        assert all(item["kind"] != "attachment" for item in client.get("/api/state").json()["resources"])
        assert client.get("/api/files").json()["used_bytes"] == len(content)

        bad = {**wanted, "size": 11, "idempotency_key": "unsafe-upload-key"}
        path = f"/api/files/uploads/{post(client, '/api/files/uploads', bad).json()['id']}"
        assert send(0, b"unsafe-test").status_code == 200
        unsafe = post(client, f"{path}/finish", {})
        assert (unsafe.status_code, unsafe.json()["error"]["code"]) == (422, "file_unsafe")
        assert send(0, b"x" * (size + 1)).status_code == 413
        assert post(client, "/api/files/empty", {"count": 1, "note": "x" * 300_000}).status_code == 413
        archive = {"op": "files.archive", "key": key}
        change = {"expected_version": 3, "idempotency_key": "http-archive", "summary": "File"}
        archived = post(client, "/api/changes", {**change, "operations": [archive]})
        assert archived.status_code == 200, archived.text
        assert client.get(f"/api/files/{key}/download").status_code == 404
        back = {"expected_version": 4, "idempotency_key": "undo-upload-key"}
        assert post(client, f"/api/changes/{archived.json()['id']}/undo", back).status_code == 200
        assert client.get(f"/api/files/{key}/download").status_code == 200
        assert client.get(f"/api/files/{key}/download").content == content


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
