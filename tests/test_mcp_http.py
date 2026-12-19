"""Protected MCP HTTP entry: tokens, scopes, limits, upload and tools."""

import asyncio
import io
import json
import re
import socket
import sqlite3
import tarfile
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx2
import pytest
import uvicorn
from cryptography.fernet import Fernet
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from share.config import Settings
from share.link_vault import VaultError
from share.mcp_auth import McpGuard
from share.mcp_http import create_app
from share.store import Store
from share.web import create_app as create_web_app

UTC = timezone.utc
BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, value=None):
        self.value = value or datetime.now(UTC)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value = self.value + timedelta(seconds=seconds)


def make_settings(tmp_path, **overrides):
    values = dict(
        data_dir=tmp_path,
        db_path=tmp_path / "share.sqlite3",
        storage_dir=tmp_path / "storage",
        max_total_bytes=50 * 1024 * 1024,
        max_files=1000,
        link_days=30,
        retention_days=30,
        healthz_token="",
        public_base_url="https://share.example",
        trusted_proxies=("127.0.0.1", "::1"),
        storage_quota_bytes=0,
        request_limit_per_client=5,
        request_limit_per_bundle=20,
        request_window_seconds=600,
        ssh_target="x",
        ssh_container="y",
        mcp_trusted_proxies=(),
        link_vault_key_file=None,
    )
    values.update(overrides)
    return Settings(**values)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Live:
    def __init__(self, app):
        self.app = app
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)
        if not self.server.started:
            raise RuntimeError("test server did not start")

    @property
    def state(self):
        return self.app.state.share_mcp

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def live(tmp_path, clock, request):
    overrides = getattr(request, "param", None) or {}
    settings = make_settings(tmp_path, **overrides)
    app = create_app(settings, now_fn=clock)
    instance = Live(app)
    try:
        yield instance
    finally:
        instance.stop()


@pytest.fixture
def vaulted(tmp_path, clock):
    key_file = tmp_path / "link.key"
    key_file.write_bytes(Fernet.generate_key())
    settings = make_settings(tmp_path, link_vault_key_file=key_file)
    app = create_app(settings, now_fn=clock)
    instance = Live(app)
    try:
        yield instance
    finally:
        instance.stop()


def issue(live, label="client", scopes=("publish", "list", "status", "revoke", "reissue")):
    return live.state["tokens"].issue(label, list(scopes))[1]


def tar_gz(files=None, root="site"):
    files = files if files is not None else {"index.html": b"<h1>hi</h1>"}
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        directory = tarfile.TarInfo(root)
        directory.type = tarfile.DIRTYPE
        tar.addfile(directory)
        for name, data in files.items():
            info = tarfile.TarInfo(f"{root}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def request(live, path, *, token=None, headers=None, method="POST", content=b"", **kwargs):
    merged = dict(headers or {})
    if token is not None:
        merged["Authorization"] = f"Bearer {token}"

    async def run():
        async with httpx2.AsyncClient(timeout=20.0) as client:
            return await client.request(
                method, live.url + path, headers=merged, content=content, **kwargs
            )

    return asyncio.run(run())


def call_tool(live, token, name, arguments, *, headers=None):
    extra = dict(headers or {})
    extra["Authorization"] = f"Bearer {token}"

    async def run():
        async with httpx2.AsyncClient(headers=extra, timeout=30.0) as http:
            async with streamable_http_client(live.url + "/mcp", http_client=http) as (
                read,
                write,
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return await session.call_tool(name, arguments)

    return asyncio.run(run())


def payload(result):
    text = result.content[0].text
    start = text.find("{")
    return json.loads(text[start:])


def plain_store(live):
    """A store on the same database with no vault, as an older deployment."""
    settings = live.state["settings"]
    return Store(settings.db_path, settings.storage_dir, **settings.store_kwargs())


def upload(live, token, body=None, *, headers=None):
    return request(
        live,
        "/v1/upload",
        token=token,
        headers=headers,
        content=body if body is not None else tar_gz(),
    )


def probe(live, token=None, *, headers=None):
    """One POST to /mcp that never opens an SSE stream."""
    merged = {"Content-Type": "application/json"}
    merged.update(headers or {})
    return request(
        live,
        "/mcp",
        token=token,
        headers=merged,
        content=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
    )


# --- authentication ----------------------------------------------------------


def test_missing_wrong_and_revoked_tokens_are_identical_401(live):
    record, good = live.state["tokens"].issue("good", ["list", "publish"])
    live.state["tokens"].revoke(record.id)

    missing = request(live, "/mcp", method="GET")
    wrong = request(live, "/mcp", token="not-a-real-token", method="GET")
    revoked = request(live, "/mcp", token=good, method="GET")

    for response in (missing, wrong, revoked):
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["ok"] is False
    assert missing.json() == wrong.json() == revoked.json()


def test_upload_without_publish_scope_is_403(live):
    viewer = issue(live, "viewer", ["list"])
    response = upload(live, viewer)
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


@pytest.mark.parametrize("live", [{"upload_quota_per_token_count": 1}], indirect=True)
def test_upload_over_quota_is_409(live):
    token = issue(live)
    assert upload(live, token).status_code == 200
    response = upload(live, token)
    assert response.status_code == 409
    assert response.json()["code"] == "upload_quota_exceeded"

    received = [row for row in event_rows(live) if row["operation"] == "upload.receive"]
    assert [(row["result"], row["reason"]) for row in received] == [
        ("failed", "upload_quota_exceeded"),
        ("ok", None),
    ]


def test_each_invalid_archive_is_recorded_once(live):
    token = issue(live)
    for _ in range(2):
        response = upload(live, token, body=b"not a tar")
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_archive"

    received = [row for row in event_rows(live) if row["operation"] == "upload.receive"]
    assert [(row["result"], row["reason"]) for row in received] == [
        ("failed", "invalid_archive"),
        ("failed", "invalid_archive"),
    ]


@pytest.mark.parametrize("live", [{"upload_max_bytes": 256}], indirect=True)
def test_upload_body_over_limit_is_413(live):
    import os

    token = issue(live)
    response = upload(live, token, body=tar_gz({"index.html": os.urandom(4096)}))
    assert response.status_code == 413

    async def chunks():
        yield tar_gz({"index.html": os.urandom(4096)})

    async def run():
        merged = {"Authorization": f"Bearer {token}"}
        async with httpx2.AsyncClient(timeout=20.0) as client:
            return await client.post(
                live.url + "/v1/upload", headers=merged, content=chunks()
            )

    streamed = asyncio.run(run())
    assert streamed.status_code == 413


def test_storage_failure_on_entry_is_503(live):
    token = issue(live)

    def boom(raw, **_kwargs):
        raise sqlite3.Error("database is locked")

    live.state["tokens"].authenticate = boom
    response = probe(live, token)
    assert response.status_code == 503
    assert response.json()["code"] == "unavailable"


# --- origin, address, limits -------------------------------------------------


@pytest.mark.parametrize(
    "live", [{"mcp_allowed_origins": ("https://app.example",)}], indirect=True
)
def test_origin_is_checked(live):
    token = issue(live, "viewer", ["list"])
    bad = probe(live, token, headers={"Origin": "https://evil.example"})
    assert bad.status_code == 403

    allowed = probe(live, token, headers={"Origin": "https://app.example"})
    assert allowed.status_code == 200
    no_origin = probe(live, token)
    assert no_origin.status_code == 200


def test_client_ip_trusts_only_the_configured_proxy():
    guard = McpGuard(":memory:", trusted_proxies=("10.0.0.2",))
    # public peer with a forwarded header: the header is ignored
    assert guard.client_ip("8.8.8.8", "198.51.100.7") == "8.8.8.8"
    # neighbouring private peer is not Caddy, so its header is ignored
    assert guard.client_ip("10.1.2.3", "10.9.9.9") == "10.1.2.3"
    # explicitly configured proxy supplies exactly one address
    assert guard.client_ip("10.0.0.2", "198.51.100.7") == "198.51.100.7"
    assert guard.client_ip("10.0.0.2", None) == "10.0.0.2"
    # a comma-separated chain or garbage is not a single IP
    assert guard.client_ip("10.0.0.2", "198.51.100.7, 10.0.0.9") is None
    assert guard.client_ip("10.0.0.2", "not-an-ip") is None
    assert guard.client_ip("10.0.0.2", "  ") is None
    # IPv6 values are normalized before use
    assert guard.client_ip("10.0.0.2", "2001:DB8::1") == "2001:db8::1"


@pytest.mark.parametrize(
    "live",
    [{"mcp_rate_per_ip": 1, "mcp_trusted_proxies": ("127.0.0.1",)}],
    indirect=True,
)
def test_configured_caddy_address_is_used_for_the_limit(live):
    token = issue(live, "viewer", ["list"])
    first = probe(live, token, headers={"X-Share-Client-IP": "198.51.100.1"})
    same = probe(live, token, headers={"X-Share-Client-IP": "198.51.100.1"})
    other = probe(live, token, headers={"X-Share-Client-IP": "198.51.100.2"})

    assert first.status_code == 200
    assert same.status_code == 429
    assert int(same.headers["retry-after"]) >= 1
    assert other.status_code == 200


@pytest.mark.parametrize("live", [{"mcp_rate_per_ip": 1}], indirect=True)
def test_direct_private_peer_cannot_spoof_the_client_address(live):
    token = issue(live, "viewer", ["list"])
    # The test peer 127.0.0.1 is private but not a configured proxy.
    first = probe(live, token, headers={"X-Share-Client-IP": "10.9.9.1"})
    second = probe(live, token, headers={"X-Share-Client-IP": "10.9.9.2"})

    assert first.status_code == 200
    # Both requests share the real peer address, so the second is over the limit.
    assert second.status_code == 429


@pytest.mark.parametrize(
    "live",
    [{"mcp_trusted_proxies": ("127.0.0.1",)}],
    indirect=True,
)
def test_proxy_with_a_malformed_address_is_rejected(live):
    token = issue(live, "viewer", ["list"])
    response = probe(live, token, headers={"X-Share-Client-IP": "10.0.0.1, 10.0.0.2"})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_client_ip"


@pytest.mark.parametrize("live", [{"mcp_rate_per_ip": 100, "mcp_rate_per_token": 2}], indirect=True)
def test_token_rate_limit_spans_mcp_and_upload(live):
    token = issue(live)
    assert upload(live, token).status_code == 200
    assert probe(live, token).status_code == 200

    third = probe(live, token)
    assert third.status_code == 429
    assert int(third.headers["retry-after"]) >= 1

    too_late_upload = upload(live, token)
    assert too_late_upload.status_code == 429


@pytest.mark.parametrize(
    "live",
    [{"mcp_auth_fail_limit": 3, "mcp_auth_fail_window_seconds": 600, "mcp_block_seconds": 900}],
    indirect=True,
)
def test_brute_force_blocks_ip_and_success_resets_counter(live, clock):
    token = issue(live, "viewer", ["list"])

    assert probe(live, "bad-1").status_code == 401
    assert probe(live, "bad-2").status_code == 401
    # success before the limit clears the accumulated failures
    assert probe(live, token).status_code == 200
    assert probe(live, "bad-3").status_code == 401
    assert probe(live, "bad-4").status_code == 401
    # third failure inside the window starts the block
    blocked = probe(live, "bad-5")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    # even a valid token is refused until the block window ends
    assert probe(live, token).status_code == 429

    clock.advance(901)
    assert probe(live, token).status_code == 200


# --- tools -------------------------------------------------------------------


def test_all_five_tools_work_and_forbidden_calls_touch_nothing(live):
    token = issue(live)
    viewer = issue(live, "viewer", ["list"])

    staged = upload(live, token)
    assert staged.status_code == 200
    upload_id = staged.json()["upload_id"]

    denied = call_tool(live, viewer, "publish", {"upload_id": upload_id, "title": "Nope"})
    assert denied.is_error is True
    assert denied.structured_content["code"] == "forbidden"

    published = call_tool(live, token, "publish", {"upload_id": upload_id, "title": "Тест"})
    assert published.is_error is False
    data = payload(published)
    assert data["url"].startswith("https://share.example/s/")
    assert data["active_until"] and data["retention_until"]
    bundle = data["id"]

    listed = payload(call_tool(live, token, "list", {}))
    assert [row["id"] for row in listed["publications"]] == [bundle]
    assert "url" not in listed["publications"][0]

    for tool, arguments in (
        ("status", {"id": bundle}),
        ("revoke", {"id": bundle}),
        ("reissue", {"id": bundle}),
    ):
        denied = call_tool(live, viewer, tool, arguments)
        assert denied.is_error is True
        assert denied.structured_content["code"] == "forbidden"

    status = payload(call_tool(live, token, "status", {"id": bundle}))
    assert status["links"][0]["state"] == "active"

    reissued = payload(call_tool(live, token, "reissue", {"id": bundle}))
    assert reissued["id"] == bundle
    assert reissued["url"] != data["url"]

    revoked = payload(call_tool(live, token, "revoke", {"id": bundle}))
    assert revoked["revoked"] >= 1
    after = payload(call_tool(live, token, "status", {"id": bundle}))
    assert all(link["state"] == "closed" for link in after["links"])

    # the repeated publish never issues a second key for the same upload
    again = call_tool(live, token, "publish", {"upload_id": upload_id, "title": "Тест"})
    assert again.is_error is True
    assert payload(again)["code"] == "already_published"
    assert payload(again)["bundle_id"] == bundle


def test_unknown_upload_and_unknown_bundle_are_tool_errors(live):
    token = issue(live)
    missing = call_tool(live, token, "publish", {"upload_id": "nope", "title": "T"})
    assert missing.is_error is True
    assert payload(missing)["code"] == "upload_not_found"

    unknown = call_tool(live, token, "status", {"id": "nope"})
    assert unknown.is_error is True
    assert payload(unknown)["code"] == "not_found"


def test_protected_responses_are_not_cached_and_leak_nothing(live, caplog):
    token = issue(live)
    staged = upload(live, token)
    assert staged.headers["cache-control"] == "no-store"

    with caplog.at_level("INFO"):
        published = call_tool(live, token, "publish", {"upload_id": staged.json()["upload_id"], "title": "T"})
    key = payload(published)["url"].split("/s/")[1].rstrip("/")

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert token not in text
    assert key not in text
    assert "index.html" not in text


# --- list_links --------------------------------------------------------------


def test_list_links_requires_both_list_and_links_read(vaulted):
    for scopes in (
        ["list"],
        ["links_read"],
        ["publish", "list", "status", "revoke", "reissue"],
    ):
        token = issue(vaulted, "partial", scopes)
        denied = call_tool(vaulted, token, "list_links", {})
        assert denied.is_error is True
        assert denied.structured_content["code"] == "forbidden"


def test_list_links_returns_urls_only_for_active_links(vaulted):
    token = issue(
        vaulted,
        "admin",
        ["publish", "list", "links_read", "status", "reissue", "revoke"],
    )
    staged = upload(vaulted, token)
    published = payload(
        call_tool(vaulted, token, "publish", {"upload_id": staged.json()["upload_id"], "title": "T"})
    )
    bundle = published["id"]
    renewed = payload(call_tool(vaulted, token, "reissue", {"id": bundle}))
    plain = plain_store(vaulted)
    hashed_only = plain.reissue(bundle)
    long_expired = plain.reissue(bundle, now=datetime(2020, 1, 1, tzinfo=UTC))
    call_tool(vaulted, token, "revoke", {"id": renewed["link_id"]})

    listed = payload(call_tool(vaulted, token, "list_links", {}))
    [publication] = listed["publications"]
    assert publication["id"] == bundle
    assert publication["title"] == "T"
    links = {link["id"]: link for link in publication["links"]}
    assert links[published["link_id"]]["url"] == published["url"]
    assert renewed["link_id"] not in links
    assert long_expired.link_id not in links
    assert set(links[hashed_only.link_id]) == {
        "id",
        "active_until",
        "retention_until",
        "url",
        "visits",
        "unique_visitors",
    }
    assert links[hashed_only.link_id]["url"] is None
    assert links[hashed_only.link_id]["visits"] == 0

    # The ordinary catalog and status never reveal a key, even for this token.
    key = published["url"].split("/s/")[1].rstrip("/")
    assert key not in json.dumps(payload(call_tool(vaulted, token, "list", {})))
    assert key not in json.dumps(payload(call_tool(vaulted, token, "status", {"id": bundle})))

    # Closing the remaining link removes the publication from list_links.
    call_tool(vaulted, token, "revoke", {"id": published["link_id"]})
    call_tool(vaulted, token, "revoke", {"id": hashed_only.link_id})
    second = upload(vaulted, token)
    fresh = payload(
        call_tool(vaulted, token, "publish", {"upload_id": second.json()["upload_id"], "title": "B"})
    )
    listed = payload(call_tool(vaulted, token, "list_links", {}))
    assert [item["id"] for item in listed["publications"]] == [fresh["id"]]


def test_corrupt_ciphertext_is_unavailable_without_a_partial_catalog(vaulted):
    token = issue(vaulted, "admin", ["publish", "list", "links_read"])
    staged = upload(vaulted, token)
    published = payload(
        call_tool(vaulted, token, "publish", {"upload_id": staged.json()["upload_id"], "title": "T"})
    )
    with sqlite3.connect(vaulted.state["settings"].db_path) as conn:
        conn.execute(
            "UPDATE links SET key_ciphertext = ? WHERE id = ?",
            (b"not-a-token", published["link_id"]),
        )

    result = call_tool(vaulted, token, "list_links", {})
    assert result.is_error is True
    assert payload(result)["code"] == "unavailable"
    assert "publications" not in payload(result)


def test_list_links_without_a_vault_is_unavailable(live):
    token = issue(live, "admin", ["list", "links_read"])
    result = call_tool(live, token, "list_links", {})
    assert result.is_error is True
    assert payload(result)["code"] == "unavailable"


def test_unreadable_or_invalid_vault_key_stops_startup(tmp_path, clock):
    with pytest.raises(VaultError):
        create_app(make_settings(tmp_path, link_vault_key_file=tmp_path / "missing.key"), now_fn=clock)

    bad = tmp_path / "bad.key"
    bad.write_bytes(b"not-a-fernet-key")
    with pytest.raises(VaultError):
        create_app(make_settings(tmp_path, link_vault_key_file=bad), now_fn=clock)


def test_mcp_app_shares_one_vaulted_store_with_uploads(vaulted):
    assert vaulted.state["store"].vault is not None
    assert vaulted.state["uploads"].store is vaulted.state["store"]


def test_list_links_returns_the_owner_table_with_optional_stats(vaulted, clock):
    editor = issue(
        vaulted, "editor", ["publish", "list", "links_read", "status", "reissue"]
    )
    staged = upload(vaulted, editor, tar_gz({"index.html": b"v1"}))
    published = payload(
        call_tool(
            vaulted,
            editor,
            "publish",
            {"upload_id": staged.json()["upload_id"], "title": "A|B\nC *x* [y](z) <b>&"},
        )
    )
    renewed = payload(call_tool(vaulted, editor, "reissue", {"id": published["id"]}))
    hashed = plain_store(vaulted).reissue(published["id"])

    store = vaulted.state["store"]
    store.record_visit(published["link_id"], "b1", now=clock())
    store.record_visit(published["link_id"], "b1", now=clock())
    store.record_visit(published["link_id"], "b2", now=clock())
    store.record_visit(renewed["link_id"], "b1", now=clock())

    full = call_tool(vaulted, editor, "list_links", {})
    data = payload(full)
    assert full.structured_content == data
    [publication] = data["publications"]
    assert publication["title"] == "A|B\nC *x* [y](z) <b>&"
    by_id = {link["id"]: link for link in publication["links"]}
    assert (by_id[published["link_id"]]["visits"], by_id[published["link_id"]]["unique_visitors"]) == (3, 2)
    assert (by_id[renewed["link_id"]]["visits"], by_id[renewed["link_id"]]["unique_visitors"]) == (1, 1)
    assert (by_id[hashed.link_id]["visits"], by_id[hashed.link_id]["unique_visitors"]) == (0, 0)
    assert by_id[hashed.link_id]["url"] is None

    table = full.content[1].text
    lines = table.splitlines()
    assert lines[0] == "| Публикация | Ссылка | Входы | Уникальные браузеры | Доступ до |"
    escaped_title = "A\\|B C \\*x\\* \\[y\\]\\(z\\) &lt;b&gt;&amp;"
    assert escaped_title in table
    rows = [
        [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip("|"))]
        for line in lines[2:]
    ]
    assert len(rows) == 3
    assert rows[0][0] == escaped_title
    assert rows[0][1] == f"<{published['url']}>"
    assert rows[0][2] == "3" and rows[0][3] == "2"
    assert rows[1][1] == f"<{renewed['url']}>"
    assert rows[1][2] == "1" and rows[1][3] == "1"
    assert rows[2][1] == "Исходный адрес не сохранён"
    assert rows[2][2] == "0" and rows[2][3] == "0"
    for row in rows:
        assert all("\n" not in cell for cell in row)

    reader = issue(vaulted, "reader", ["publish", "list", "links_read"])
    without_status = call_tool(vaulted, reader, "list_links", {})
    [plain_publication] = payload(without_status)["publications"]
    for link in plain_publication["links"]:
        assert set(link) == {"id", "active_until", "retention_until", "url"}
    plain_table = without_status.content[1].text
    assert "Входы" not in plain_table and "Уникальные" not in plain_table
    assert "Исходный адрес не сохранён" in plain_table

    only_list = issue(vaulted, "catalog", ["list"])
    denied = call_tool(vaulted, only_list, "list_links", {})
    assert denied.is_error is True
    assert denied.structured_content["code"] == "forbidden"
    catalog = payload(call_tool(vaulted, only_list, "list", {}))
    dumped = json.dumps(catalog)
    assert "/s/" not in dumped
    assert "visits" not in dumped and "unique_visitors" not in dumped
    assert set(catalog["publications"][0]) == {
        "id",
        "title",
        "main_file",
        "created_at",
        "state",
        "active_until",
        "retention_until",
        "links",
    }


def test_protected_response_gets_no_store(vaulted):
    token = issue(vaulted, "admin", ["list", "links_read"])
    allowed = probe(vaulted, token)
    assert allowed.status_code == 200
    assert allowed.headers["cache-control"] == "no-store"

    record, raw = vaulted.state["tokens"].issue("revoked", ["list", "links_read"])
    vaulted.state["tokens"].revoke(record.id)
    denied = probe(vaulted, raw)
    assert denied.status_code == 401
    assert denied.headers["cache-control"] == "no-store"


# --- stats -------------------------------------------------------------------


def publish_one(live, token, title="T"):
    staged = upload(live, token)
    return payload(
        call_tool(
            live, token, "publish", {"upload_id": staged.json()["upload_id"], "title": title}
        )
    )


def test_stats_requires_the_status_scope(live):
    for scopes in (["list"], ["publish", "list", "links_read", "revoke", "reissue"]):
        token = issue(live, "partial", scopes)
        denied = call_tool(live, token, "stats", {"id": "any"})
        assert denied.is_error is True
        assert denied.structured_content["code"] == "forbidden"

    token = issue(live, "status-only", ["status"])
    assert token


def test_stats_reports_zero_for_old_material(live):
    token = issue(live, "status", ["publish", "status"])
    published = publish_one(live, token, "Old")
    result = call_tool(live, token, "stats", {"id": published["id"]})
    data = payload(result)
    assert data["ok"] is True
    assert data["id"] == published["id"]
    assert data["title"] == "Old"
    [link] = data["links"]
    assert link == {
        "id": published["link_id"],
        "state": "active",
        "visits": 0,
        "unique_visitors": 0,
    }


def test_stats_counts_visits_and_hides_identity(live, clock):
    token = issue(live, "status", ["publish", "status"])
    published = publish_one(live, token)
    store = live.state["store"]
    store.record_visit(published["link_id"], "synthetic-browser-a", now=clock())
    store.record_visit(published["link_id"], "synthetic-browser-a", now=clock())
    store.record_visit(published["link_id"], "synthetic-browser-b", now=clock())

    data = payload(call_tool(live, token, "stats", {"id": published["id"]}))
    [link] = data["links"]
    assert (link["visits"], link["unique_visitors"]) == (3, 2)

    dumped = json.dumps(data)
    assert published["url"].split("/s/")[1].rstrip("/") not in dumped
    assert "/s/" not in dumped
    assert "share_visitor" not in dumped
    assert "synthetic-browser" not in dumped
    assert "cookie" not in dumped and "fingerprint" not in dumped and "ip" not in dumped
    assert set(link) == {"id", "state", "visits", "unique_visitors"}


def test_stats_unknown_publication_is_not_found(live):
    token = issue(live, "status", ["status"])
    result = call_tool(live, token, "stats", {"id": "nope"})
    assert result.is_error is True
    assert payload(result)["code"] == "not_found"


# --- update ------------------------------------------------------------------


def test_update_requires_both_scopes(vaulted):
    publish_only = issue(vaulted, "p1", ["publish"])
    update_only = issue(vaulted, "u1", ["update"])
    for token in (publish_only, update_only):
        denied = call_tool(vaulted, token, "update", {"upload_id": "x", "id": "y"})
        assert denied.is_error is True
        assert denied.structured_content["code"] == "forbidden"


def test_update_switches_every_link_and_keeps_the_publication(vaulted, clock):
    editor = issue(
        vaulted,
        "editor",
        ["publish", "update", "status", "list", "links_read", "reissue", "revoke"],
    )
    first = upload(
        vaulted,
        editor,
        tar_gz({"index.html": b"<h1>v1</h1>", "old.css": b"old"}),
    )
    published = payload(
        call_tool(
            vaulted,
            editor,
            "publish",
            {"upload_id": first.json()["upload_id"], "title": "Synthetic"},
        )
    )
    renewed = payload(call_tool(vaulted, editor, "reissue", {"id": published["id"]}))
    vaulted.state["store"].record_visit(published["link_id"], "browser", now=clock())
    status_before = payload(call_tool(vaulted, editor, "status", {"id": published["id"]}))
    links_before = payload(call_tool(vaulted, editor, "list_links", {}))

    second = upload(
        vaulted,
        editor,
        tar_gz({"index.html": b"<h1>v2</h1>", "new.txt": b"new"}),
    )
    result = payload(
        call_tool(
            vaulted,
            editor,
            "update",
            {"upload_id": second.json()["upload_id"], "id": published["id"]},
        )
    )
    assert result == {
        "ok": True,
        "id": published["id"],
        "main_file": "index.html",
    }
    assert "/s/" not in json.dumps(result)

    status_after = payload(call_tool(vaulted, editor, "status", {"id": published["id"]}))
    assert status_after["links"] == status_before["links"]
    counters = payload(call_tool(vaulted, editor, "stats", {"id": published["id"]}))["links"]
    by_link = {item["id"]: item for item in counters}
    assert by_link[published["link_id"]]["visits"] == 1
    assert by_link[renewed["link_id"]]["visits"] == 0
    assert payload(call_tool(vaulted, editor, "list_links", {})) == links_before

    web = create_web_app(vaulted.state["store"], now_fn=clock)
    client = web.test_client()
    for item in (published, renewed):
        key = item["url"].split("/s/")[1].rstrip("/")
        root = client.get(f"/s/{key}/", base_url="https://share.example")
        assert root.status_code == 200
        assert root.data == b"<h1>v2</h1>"
        assert client.get(
            f"/s/{key}/new.txt", base_url="https://share.example"
        ).data == b"new"
        assert (
            client.get(f"/s/{key}/old.css", base_url="https://share.example").status_code
            == 404
        )


def test_update_conflicts_and_repeats_keep_the_result(vaulted):
    editor = issue(vaulted, "editor", ["publish", "update", "status"])
    first = upload(vaulted, editor, tar_gz({"index.html": b"v1"}))
    published = payload(
        call_tool(
            vaulted,
            editor,
            "publish",
            {"upload_id": first.json()["upload_id"], "title": "T"},
        )
    )
    other = upload(vaulted, editor, tar_gz({"index.html": b"other"}))
    other_bundle = payload(
        call_tool(
            vaulted,
            editor,
            "publish",
            {"upload_id": other.json()["upload_id"], "title": "Other"},
        )
    )

    replacement = upload(vaulted, editor, tar_gz({"index.html": b"v2"}))
    arguments = {
        "upload_id": replacement.json()["upload_id"],
        "id": published["id"],
    }
    assert payload(call_tool(vaulted, editor, "update", arguments))["ok"] is True
    assert payload(call_tool(vaulted, editor, "update", arguments))["ok"] is True

    conflict = call_tool(
        vaulted, editor, "update", {**arguments, "id": other_bundle["id"]}
    )
    assert conflict.is_error is True
    assert payload(conflict)["code"] == "update_conflict"

    missing_upload = upload(vaulted, editor, tar_gz({"index.html": b"v3"}))
    missing = call_tool(
        vaulted,
        editor,
        "update",
        {"upload_id": missing_upload.json()["upload_id"], "id": "unknown"},
    )
    assert missing.is_error is True
    assert payload(missing)["code"] == "not_found"


# --- administrative action log ------------------------------------------------


def event_rows(live):
    with sqlite3.connect(live.state["settings"].db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM admin_events ORDER BY ts DESC, id DESC")]


def actions(live):
    return [
        (row["operation"], row["result"], row["source"])
        for row in event_rows(live)
        if row["operation"] != "token.issue"
    ]


def break_action_log(live):
    with sqlite3.connect(live.state["settings"].db_path) as conn:
        conn.execute(
            "CREATE TRIGGER no_audit BEFORE INSERT ON admin_events"
            " BEGIN SELECT RAISE(ABORT, 'audit down'); END"
        )


def received_actor(rows):
    """Every operation row belongs to the token that authenticated it."""
    assert {row["actor_id"] for row in rows} == {rows[0]["actor_id"]}
    assert {row["actor_label"] for row in rows} == {"MacBook"}
    return True


def test_mcp_records_source_actor_and_one_event_per_action(live):
    token = issue(live, "MacBook", ["publish", "list", "status"])
    staged = upload(live, token)
    call_tool(live, token, "publish", {"upload_id": staged.json()["upload_id"], "title": "Synthetic"})

    assert actions(live) == [
        ("publication.publish", "ok", "mcp"),
        ("upload.receive", "ok", "upload"),
    ]
    rows = [row for row in event_rows(live) if row["operation"] != "token.issue"]
    [issued] = [row for row in event_rows(live) if row["operation"] == "token.issue"]
    assert received_actor(rows)
    assert issued["actor_id"] != issued["target_id"]
    assert issued["target_id"] == rows[0]["actor_id"]
    assert "127.0.0.1" not in json.dumps(event_rows(live))
    assert staged.json()["upload_id"] not in [row["target_id"] for row in rows if row["operation"] == "publication.publish"]

    repeat = call_tool(live, token, "publish", {"upload_id": staged.json()["upload_id"], "title": "Synthetic"})
    assert repeat.is_error is True
    assert actions(live)[0] == ("publication.publish", "repeated", "mcp")
    assert event_rows(live)[0]["reason"] == "already_published"
    assert len(event_rows(live)) == 4


def test_reads_are_recorded_once_and_denials_once(live):
    owner = issue(live, "MacBook", ["list", "status"])
    viewer = issue(live, "MiniPC", ["list"])
    payload(call_tool(live, owner, "list", {}))
    payload(call_tool(live, owner, "list", {}))
    denied = call_tool(live, viewer, "stats", {"id": "x"})
    assert denied.structured_content["code"] == "forbidden"

    assert actions(live) == [
        ("publication.stats", "denied", "mcp"),
        ("catalog.list", "ok", "mcp"),
        ("catalog.list", "ok", "mcp"),
    ]
    assert event_rows(live)[0]["reason"] == "missing_scope"


def test_repeated_update_is_recorded_as_a_repeat(vaulted):
    owner = issue(vaulted, "MacBook", ["publish", "update"])
    first = upload(vaulted, owner)
    published = payload(
        call_tool(
            vaulted, owner, "publish", {"upload_id": first.json()["upload_id"], "title": "T"}
        )
    )
    staged = upload(vaulted, owner)
    arguments = {"upload_id": staged.json()["upload_id"], "id": published["id"]}
    assert payload(call_tool(vaulted, owner, "update", arguments))["ok"] is True
    assert payload(call_tool(vaulted, owner, "update", arguments))["ok"] is True

    assert actions(vaulted)[0] == ("publication.update", "repeated", "mcp")
    assert event_rows(vaulted)[0]["reason"] == "saved_result"
    assert actions(vaulted)[1] == ("publication.update", "ok", "mcp")


def test_sensitive_read_requires_its_log_entry(vaulted, clock):
    owner = issue(vaulted, "MacBook", ["publish", "list", "links_read"])
    published = publish_one(vaulted, owner)
    break_action_log(vaulted)

    denied = call_tool(vaulted, owner, "list_links", {})
    assert denied.is_error is True
    assert payload(denied)["code"] == "unavailable"
    assert "publications" not in payload(denied)

    ordinary = payload(call_tool(vaulted, owner, "list", {}))
    assert ordinary["audit"] == "unavailable"
    assert [row["id"] for row in ordinary["publications"]] == [published["id"]]

    web = create_web_app(vaulted.state["store"], now_fn=clock)
    key = published["url"].split("/s/")[1].rstrip("/")
    assert web.test_client().get(f"/s/{key}/", base_url="https://share.example").status_code == 200


def test_failed_log_write_rolls_back_the_publication(live):
    token = issue(live, "MacBook", ["publish"])
    staged = upload(live, token)
    upload_id = staged.json()["upload_id"]
    bundle_id = live.state["uploads"].bundle_id_for(upload_id)
    break_action_log(live)

    failed = call_tool(live, token, "publish", {"upload_id": upload_id, "title": "T"})
    assert failed.is_error is True
    assert payload(failed)["code"] == "unavailable"

    with sqlite3.connect(live.state["settings"].db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM bundles").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 0
    assert not (live.state["settings"].storage_dir / "bundles" / bundle_id).exists()
