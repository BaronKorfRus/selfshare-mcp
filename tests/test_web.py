import logging
from datetime import datetime, timedelta, timezone

import pytest

from share.store import Store
from share.web import create_app, install_log_redaction

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(days=0):
    return BASE + timedelta(days=days)


def make_folder(root, files):
    root.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.fixture
def clock():
    return [BASE]


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "share.sqlite3", tmp_path / "storage")


@pytest.fixture
def app(store, clock):
    return create_app(
        store,
        now_fn=lambda: clock[0],
        healthz_token="test-token",
        base_url="https://share.example",
    )


@pytest.fixture
def client(app):
    return app.test_client()


def site(tmp_path, name, files=None):
    files = files or {"index.html": b"<h1>hello</h1>", "assets/site.css": b"body{}"}
    return make_folder(tmp_path / name, files)


# --- serving -----------------------------------------------------------------


def test_serve_minisite_root_and_assets(store, client, tmp_path):
    issued = store.publish(site(tmp_path, "a"), "Site A", now=BASE)

    root = client.get(f"/s/{issued.key}/")
    assert root.status_code == 200
    assert b"<h1>hello</h1>" in root.data
    assert root.headers["Cache-Control"] == "no-store"
    assert root.headers["X-Content-Type-Options"] == "nosniff"
    csp = root.headers["Content-Security-Policy"]
    assert "sandbox" in csp and "script-src 'none'" in csp

    css = client.get(f"/s/{issued.key}/assets/site.css")
    assert css.status_code == 200
    assert css.mimetype == "text/css"


def test_serve_single_file(store, client, tmp_path):
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF-1.4")
    issued = store.publish(f, "Report", now=BASE)

    root = client.get(f"/s/{issued.key}/")
    assert root.status_code == 200
    assert root.mimetype == "application/pdf"
    assert client.get(f"/s/{issued.key}/report.pdf").status_code == 200


def test_bundles_are_isolated(store, client, tmp_path):
    a = store.publish(site(tmp_path, "a", {"index.html": b"A", "a.txt": b"a-secret"}), "A", now=BASE)
    b = store.publish(site(tmp_path, "b", {"index.html": b"B", "b.txt": b"b-secret"}), "B", now=BASE)

    assert b"a-secret" in client.get(f"/s/{a.key}/a.txt").data
    assert client.get(f"/s/{a.key}/b.txt").status_code == 404
    assert client.get(f"/s/{b.key}/a.txt").status_code == 404
    assert client.get(f"/s/{a.key}/b.txt").data != b"b-secret"


def test_dangerous_paths_are_rejected(store, client, tmp_path):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    for path in (
        f"/s/{issued.key}/../b/index.html",
        f"/s/{issued.key}/..%2F..%2Fetc%2Fpasswd",
        f"/s/{issued.key}/%2e%2e/%2e%2e/etc/passwd",
        f"/s/{issued.key}//etc/passwd",
        f"/s/{issued.key}/assets/%00.png",
    ):
        resp = client.get(path, follow_redirects=True)
        assert resp.status_code in (400, 404), path


def test_active_content_is_downloaded(store, client, tmp_path):
    issued = store.publish(
        site(tmp_path, "a", {"index.html": b"x", "logo.svg": b"<svg/>"}),
        "A",
        now=BASE,
    )
    resp = client.get(f"/s/{issued.key}/logo.svg")
    assert resp.status_code == 200
    assert "attachment" in resp.headers.get("Content-Disposition", "")


def test_head_and_range(store, client, tmp_path):
    issued = store.publish(
        site(tmp_path, "a", {"index.html": b"0123456789abcdef"}),
        "A",
        now=BASE,
    )
    head = client.head(f"/s/{issued.key}/")
    assert head.status_code == 200
    assert head.data == b""

    ranged = client.get(f"/s/{issued.key}/", headers={"Range": "bytes=0-3"})
    assert ranged.status_code == 206
    assert ranged.data == b"0123"


def test_unknown_key_shows_closed_page_without_form(store, client):
    resp = client.get("/s/unknown-key/")
    assert resp.status_code == 404
    assert b"username" not in resp.data


def test_revoked_link_is_closed_and_no_form(store, client, tmp_path):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    store.revoke(issued.link_id, now=at(days=1))

    root = client.get(f"/s/{issued.key}/")
    assert root.status_code == 410
    assert b"username" not in root.data
    assert client.get(f"/s/{issued.key}/assets/site.css").status_code == 410


# --- expiry form -------------------------------------------------------------


def test_form_shown_in_storage_window(store, client, tmp_path, clock):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    clock[0] = at(days=31)

    root = client.get(f"/s/{issued.key}/")
    assert root.status_code == 200
    body = root.data.decode()
    assert "Запросить повторный доступ" in body
    assert 'name="username"' in body
    assert "@username" in body
    assert "ТГ ник" in body

    # Attachments stop serving during the storage window.
    assert client.get(f"/s/{issued.key}/assets/site.css").status_code == 410


def test_no_form_after_purge(store, client, tmp_path, clock):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    clock[0] = at(days=60)
    store.purge(now=at(days=60))

    root = client.get(f"/s/{issued.key}/")
    assert root.status_code in (404, 410)
    assert b"username" not in root.data


def test_post_request_access(store, client, tmp_path, clock):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    clock[0] = at(days=31)

    resp = client.post(f"/request-access/{issued.key}", data={"username": "nickname"})
    assert resp.status_code == 200
    assert b"username" not in resp.data  # confirmation, not the form

    pending = store.pending_notifications(now=at(days=31))
    assert len(pending) == 1
    assert pending[0].username == "nickname"

    # Duplicate press is merged.
    client.post(f"/request-access/{issued.key}", data={"username": "nickname"})
    assert len(store.pending_notifications(now=at(days=31))) == 1


def test_post_request_access_validation_and_window(store, client, tmp_path, clock):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)

    # Active link: form is not open.
    assert client.post(f"/request-access/{issued.key}", data={"username": "nickname"}).status_code == 410

    clock[0] = at(days=31)
    bad = client.post(f"/request-access/{issued.key}", data={"username": "bad nick!"})
    assert bad.status_code == 400
    assert b"username" in bad.data

    clock[0] = at(days=60)
    assert client.post(f"/request-access/{issued.key}", data={"username": "nickname"}).status_code == 410


def test_form_rate_limit_returns_429(tmp_path, clock):
    store = Store(
        tmp_path / "share.sqlite3",
        tmp_path / "storage",
        request_limit_per_client=1,
        request_limit_per_bundle=100,
    )
    app = create_app(store, now_fn=lambda: clock[0], healthz_token="t")
    client = app.test_client()
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    clock[0] = at(days=31)

    assert client.post(f"/request-access/{issued.key}", data={"username": "nick_one"}).status_code == 200
    second = client.post(f"/request-access/{issued.key}", data={"username": "nick_two"})
    assert second.status_code == 429
    assert second.headers["Retry-After"]


def test_wrong_key_rate_limit(tmp_path, clock):
    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    app = create_app(store, now_fn=lambda: clock[0], miss_limit=2)
    client = app.test_client()
    assert client.get("/s/nope-1/").status_code == 404
    assert client.get("/s/nope-2/").status_code == 404
    limited = client.get("/s/nope-3/")
    assert limited.status_code == 429
    assert limited.headers["Retry-After"]


# --- logging -----------------------------------------------------------------


def test_secret_paths_are_redacted_from_logs(caplog):
    logger = logging.getLogger("werkzeug")
    install_log_redaction(logger)
    with caplog.at_level(logging.INFO, logger="werkzeug"):
        logger.info('GET /s/top-secret-key/ HTTP/1.1" 200')
        logger.info("POST /request-access/another-secret HTTP/1.1")
    for record in caplog.records:
        assert "top-secret-key" not in record.getMessage()
        assert "another-secret" not in record.getMessage()


def test_request_form_does_not_log_nickname(store, client, tmp_path, clock, caplog):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    clock[0] = at(days=31)
    with caplog.at_level(logging.DEBUG):
        client.post(f"/request-access/{issued.key}", data={"username": "private_nick"})
    for record in caplog.records:
        assert "private_nick" not in record.getMessage()


# --- visit statistics --------------------------------------------------------

HTTPS = "https://share.example"


def open_path(client, path, **kwargs):
    kwargs.setdefault("base_url", HTTPS)
    return client.get(path, **kwargs)


def test_visits_count_two_browsers_and_ignore_resources(store, app, tmp_path):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    first = app.test_client()
    second = app.test_client()

    assert open_path(first, f"/s/{issued.key}/").status_code == 200
    assert open_path(first, f"/s/{issued.key}/").status_code == 200
    assert open_path(first, f"/s/{issued.key}/assets/site.css").status_code == 200
    redirected = open_path(second, f"/s/{issued.key}", follow_redirects=True)
    assert [response.status_code for response in redirected.history] == [307]
    assert redirected.request.path == f"/s/{issued.key}/"
    assert redirected.status_code == 200

    [link] = store.visit_stats(issued.bundle_id, now=BASE).links
    assert (link.visits, link.unique_visitors) == (3, 2)


def test_visit_cookie_is_private_and_reused(store, app, tmp_path):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    client = app.test_client()

    first = open_path(client, f"/s/{issued.key}/")
    cookie = first.headers["Set-Cookie"]
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Path=/s/" in cookie
    assert "Max-Age=2592000" in cookie
    # The cookie value is not the stored fingerprint and appears nowhere in SQLite.
    value = cookie.split(";", 1)[0].split("=", 1)[1]
    assert value.encode() not in store.db_path.read_bytes()

    open_path(client, f"/s/{issued.key}/")
    [link] = store.visit_stats(issued.bundle_id, now=BASE).links
    assert (link.visits, link.unique_visitors) == (2, 1)


def test_visit_counts_explicit_main_file_only(store, app, tmp_path):
    issued = store.publish(
        site(tmp_path, "a", {"index.html": b"root", "other.html": b"other"}),
        "A",
        now=BASE,
    )
    client = app.test_client()

    open_path(client, f"/s/{issued.key}/")
    open_path(client, f"/s/{issued.key}/index.html")
    open_path(client, f"/s/{issued.key}/other.html")

    [link] = store.visit_stats(issued.bundle_id, now=BASE).links
    assert link.visits == 2


def test_visit_ignores_head_range_and_prefetch(store, app, tmp_path):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    client = app.test_client()

    client.head(f"/s/{issued.key}/", base_url=HTTPS)
    assert open_path(client, f"/s/{issued.key}/", headers={"Range": "bytes=0-3"}).status_code == 206
    assert (
        open_path(client, f"/s/{issued.key}/", headers={"Purpose": "prefetch"}).status_code
        == 200
    )
    assert (
        open_path(
            client, f"/s/{issued.key}/", headers={"Sec-Purpose": "prefetch;prerender"}
        ).status_code
        == 200
    )

    [link] = store.visit_stats(issued.bundle_id, now=BASE).links
    assert (link.visits, link.unique_visitors) == (0, 0)


def test_visit_ignores_missing_expired_and_revoked_links(store, app, tmp_path, clock):
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    client = app.test_client()

    assert open_path(client, "/s/unknown-key/").status_code == 404

    clock[0] = at(days=31)
    assert open_path(client, f"/s/{issued.key}/").status_code == 200  # form page
    [link] = store.visit_stats(issued.bundle_id, now=at(days=31)).links
    assert link.state == "expired"
    assert link.visits == 0

    clock[0] = at(days=2)
    store.revoke(issued.link_id, now=at(days=2))
    assert open_path(client, f"/s/{issued.key}/").status_code == 410
    [link] = store.visit_stats(issued.bundle_id, now=at(days=2)).links
    assert (link.state, link.visits) == ("closed", 0)


def test_visit_write_failure_keeps_response_and_download_slot(
    tmp_path, clock, monkeypatch, caplog
):
    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    issued = store.publish(site(tmp_path, "a"), "A", now=BASE)
    app = create_app(store, now_fn=lambda: clock[0], download_limit=1)
    client = app.test_client()

    def boom(*args, **kwargs):
        raise __import__("sqlite3").OperationalError("database is locked")

    monkeypatch.setattr(store, "record_visit", boom)
    with caplog.at_level(logging.WARNING):
        failed = open_path(client, f"/s/{issued.key}/", buffered=True)
    assert failed.status_code == 200
    assert b"hello" in failed.data
    assert "Set-Cookie" not in failed.headers
    failed.close()

    # The slot was released and the key is absent from the diagnostic line.
    following = open_path(client, f"/s/{issued.key}/", buffered=True)
    assert following.status_code == 200
    following.close()
    for record in caplog.records:
        assert issued.key not in record.getMessage()


# --- content replacement -----------------------------------------------------


def test_stale_content_pointer_is_resolved_once(store, client, tmp_path, clock, monkeypatch):
    issued = store.publish(
        site(tmp_path, "a", {"index.html": b"v1", "old.txt": b"old"}),
        "A",
        now=BASE,
    )
    new_dir = "content-v2"
    (store.bundles_dir / new_dir).mkdir()
    (store.bundles_dir / new_dir / "index.html").write_bytes(b"v2")
    store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=1),
    )
    store.cleanup_content_dirs()

    from dataclasses import replace

    real = store.resolve
    calls = {"n": 0}

    def stale(key, *, now=None):
        resolved = real(key, now=now)
        if calls["n"] == 0:
            calls["n"] += 1
            return replace(resolved, content_dir=issued.bundle_id)
        return resolved

    monkeypatch.setattr(store, "resolve", stale)
    clock[0] = at(days=1)
    root = client.get(f"/s/{issued.key}/")
    assert root.status_code == 200
    assert root.data == b"v2"
    assert calls["n"] == 1
    assert client.get(f"/s/{issued.key}/old.txt").status_code == 404


def test_open_stream_finishes_after_content_replaced(tmp_path, clock):
    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    old = b"v1" * (256 * 1024)
    issued = store.publish(
        site(tmp_path, "a", {"index.html": old}), "A", now=BASE
    )
    app = create_app(store, now_fn=lambda: clock[0])
    client = app.test_client()

    stream = client.get(f"/s/{issued.key}/", buffered=False)
    iterator = iter(stream.response)
    first = next(iterator)
    assert len(first) < len(old)

    new_dir = "content-while-open"
    (store.bundles_dir / new_dir).mkdir()
    (store.bundles_dir / new_dir / "index.html").write_bytes(b"v2")
    store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=1),
    )
    store.cleanup_content_dirs()
    rest = b"".join(iterator)
    stream.close()
    assert first + rest == old


def test_file_vanishing_after_safe_path_switches_to_new_content(
    tmp_path, clock, monkeypatch
):
    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    issued = store.publish(site(tmp_path, "a", {"index.html": b"v1"}), "A", now=BASE)
    new_dir = "content-after-read"
    (store.bundles_dir / new_dir).mkdir()
    (store.bundles_dir / new_dir / "index.html").write_bytes(b"v2")
    app = create_app(store, now_fn=lambda: clock[0], download_limit=1)
    client = app.test_client()

    real_safe = store.safe_path
    state = {"switched": False}

    def racing(directory, rel):
        candidate = real_safe(directory, rel)
        if not state["switched"] and directory == issued.bundle_id:
            state["switched"] = True
            store.switch_content(
                issued.bundle_id,
                content_dir=new_dir,
                main_file="index.html",
                expected_dir=issued.bundle_id,
                now=BASE,
            )
            candidate.unlink()
        return candidate

    monkeypatch.setattr(store, "safe_path", racing)
    resp = client.get(f"/s/{issued.key}/", buffered=True)
    assert resp.status_code == 200
    assert resp.data == b"v2"
    resp.close()

    # The aborted first open released its download slot.
    again = client.get(f"/s/{issued.key}/", buffered=True)
    assert again.status_code == 200
    assert again.data == b"v2"
    again.close()


def test_vanished_file_without_pointer_change_is_a_404(tmp_path, clock, monkeypatch):
    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    issued = store.publish(
        site(tmp_path, "a", {"index.html": b"v1", "assets/site.css": b"body{}"}),
        "A",
        now=BASE,
    )
    app = create_app(store, now_fn=lambda: clock[0], download_limit=1)
    client = app.test_client()

    real_safe = store.safe_path
    state = {"done": False}

    def vanishing(directory, rel):
        candidate = real_safe(directory, rel)
        if not state["done"] and rel == "index.html":
            state["done"] = True
            candidate.unlink()
        return candidate

    monkeypatch.setattr(store, "safe_path", vanishing)
    assert client.get(f"/s/{issued.key}/").status_code == 404
    asset = client.get(f"/s/{issued.key}/assets/site.css", buffered=True)
    assert asset.status_code == 200
    asset.close()


# --- healthz -----------------------------------------------------------------


def test_healthz_with_valid_key(store, client):
    store.beat("worker", now=BASE)
    resp = client.get("/healthz", headers={"Authorization": "Bearer test-token"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "ok"
    assert body["problems"] == []
    assert list(body["components"]) == ["db", "worker", "requests", "storage"]
    assert body["checked_at"]
    assert resp.headers["Cache-Control"] == "no-store"


def test_healthz_without_and_with_wrong_key(store, client):
    store.beat("worker", now=BASE)
    missing = client.get("/healthz")
    wrong = client.get("/healthz", headers={"Authorization": "Bearer nope"})
    for resp in (missing, wrong):
        assert resp.status_code == 200
        body = resp.get_json()
        assert body == {"status": "ok"}


def test_healthz_fail_returns_503(store, client):
    # No worker heartbeat -> worker component fails.
    resp = client.get("/healthz", headers={"Authorization": "Bearer test-token"})
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["status"] == "fail"
    assert "worker" in body["problems"]


def test_healthz_does_not_leak_exception_text(store, client, monkeypatch):
    store.beat("worker", now=BASE)

    def boom():
        raise RuntimeError("super-secret-db-path")

    monkeypatch.setattr(store, "db_ok", boom)
    resp = client.get("/healthz", headers={"Authorization": "Bearer test-token"})
    assert resp.status_code == 503
    assert b"super-secret-db-path" not in resp.data
    body = resp.get_json()
    assert body["components"]["db"] == {"status": "fail"}


# --- download slot lifecycle ------------------------------------------------


def _limited_app(tmp_path, clock, *, limit=1):
    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    issued = store.publish(
        site(
            tmp_path,
            "a",
            {
                "index.html": b"<h1>slots</h1>",
                "assets/site.css": b"body{}",
                "bundle.zip": b"PK\x03\x04synthetic-zip",
                "logo.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
                "big.bin": b"x" * (1024 * 1024),
            },
        ),
        "Slots",
        now=BASE,
    )
    app = create_app(store, now_fn=lambda: clock[0], download_limit=limit)
    return app.test_client(), issued.key


def test_download_slot_released_after_full_gets(tmp_path, clock):
    client, key = _limited_app(tmp_path, clock, limit=1)

    for attempt in range(3):
        resp = client.get(f"/s/{key}/", buffered=True)
        assert resp.status_code == 200, f"buffered GET #{attempt + 1} got {resp.status_code}"
        assert b"slots" in resp.data
        resp.close()


def test_download_slot_released_after_range_and_head(tmp_path, clock):
    client, key = _limited_app(tmp_path, clock, limit=1)

    ranged = client.get(f"/s/{key}/", headers={"Range": "bytes=0-3"}, buffered=True)
    assert ranged.status_code == 206
    assert ranged.data == b"<h1>"
    ranged.close()

    head = client.head(f"/s/{key}/", buffered=True)
    assert head.status_code == 200
    head.close()

    after = client.get(f"/s/{key}/", buffered=True)
    assert after.status_code == 200
    after.close()


def test_download_slot_released_after_partial_read_close(tmp_path, clock):
    client, key = _limited_app(tmp_path, clock, limit=1)

    streaming = client.get(f"/s/{key}/big.bin", buffered=False)
    iterator = iter(streaming.response)
    first = next(iterator)
    assert first
    streaming.close()

    after = client.get(f"/s/{key}/", buffered=True)
    assert after.status_code == 200
    after.close()


def test_download_slot_busy_returns_503_then_recovers(tmp_path, clock):
    client, key = _limited_app(tmp_path, clock, limit=1)

    held = client.get(f"/s/{key}/big.bin", buffered=False)
    try:
        busy = client.get(f"/s/{key}/", buffered=True)
        assert busy.status_code == 503
        assert busy.headers["Retry-After"] == "1"
        assert busy.headers["Cache-Control"] == "no-store"
        assert busy.headers["X-Content-Type-Options"] == "nosniff"
    finally:
        held.close()

    recovered = client.get(f"/s/{key}/", buffered=True)
    assert recovered.status_code == 200
    recovered.close()


def test_zip_download_headers_and_slot_release(tmp_path, clock):
    client, key = _limited_app(tmp_path, clock, limit=1)

    zip_resp = client.get(f"/s/{key}/bundle.zip", buffered=True)
    assert zip_resp.status_code == 200
    assert zip_resp.mimetype == "application/zip"
    assert zip_resp.headers["Cache-Control"] == "no-store"
    assert zip_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Disposition" in zip_resp.headers
    zip_resp.close()

    svg = client.get(f"/s/{key}/logo.svg", buffered=True)
    assert svg.status_code == 200
    assert "attachment" in svg.headers.get("Content-Disposition", "")
    svg.close()

    after = client.get(f"/s/{key}/", buffered=True)
    assert after.status_code == 200
    after.close()



def test_limiter_forgets_idle_buckets(monkeypatch):
    from share import web
    limiter=web._MissLimiter(2)
    clock=[1]
    monkeypatch.setattr(web,"time",type("Clock",(),{"monotonic":lambda:clock[0]}))
    for _ in range(100):
        limiter.hit("first")
    assert len(limiter._hits["first"])==3
    clock[0]+=65
    assert not limiter.hit("second")
    assert "first" not in limiter._hits


def test_about_and_brand(store, client, tmp_path, monkeypatch):
    monkeypatch.setenv("SHARE_PROJECT_URL", "https://github.com/example/selfshare-mcp")
    about = client.get("/about/")
    assert about.status_code == 200 and b"github.com/example/selfshare-mcp" in about.data
    assert about.headers["Referrer-Policy"] == "no-referrer"
    html = b'<html><head></head><body class="test">Hi</body></html>'
    issued = store.publish(site(tmp_path, "branded", {"index.html": html}), "Demo", now=BASE)
    page = client.get(f"/s/{issued.key}/")
    assert b'href="/about/"' in page.data and b'noopener noreferrer' in page.data
    assert page.content_length == len(page.data)
    assert b"<script" not in page.data


def test_about_screenshots(client, monkeypatch):
    monkeypatch.delenv("SHARE_PROJECT_URL", raising=False)
    for response in (client.get("/"), client.head("/")):
        assert response.status_code == 302 and response.headers["Location"] == "/about/"
    page = client.get("/about/")
    assert "Шаринг проектов и файлов" in page.text
    assert "github.com/example/" not in page.text
    for name in ("catalog", "tiles", "stats", "videos", "upload"):
        url = f"/about/{name}.webp"
        assert f'src="{url}"' in page.text and f'href="{url}"' in page.text
        image = client.get(url)
        assert image.status_code == 200 and image.mimetype == "image/webp"
        assert image.data[8:12] == b"WEBP"
    assert client.get("/about/other.webp").status_code == 404


@pytest.mark.parametrize("agent", ["TelegramBot (like TwitterBot)", "WhatsApp/2.0", "Slackbot-LinkExpanding"])
def test_social_card(store, tmp_path, agent):
    import re
    from io import BytesIO
    from PIL import Image

    app = create_app(store, now_fn=lambda: BASE, base_url="https://share.example")
    client = app.test_client()
    html = b'<html><head><meta name="description" content="Plan &amp; notes"></head><body>Private body</body></html>'
    issued = store.publish(site(tmp_path, "landing", {"index.html": html}), "A <B>", now=BASE)
    path = f"/s/{issued.key}/"
    page = client.get(path, headers={"User-Agent": agent, "Host": "wrong.example"})
    assert page.status_code == 200 and not page.headers.get("Set-Cookie")
    assert 'property="og:title" content="A &lt;B&gt;"' in page.text
    assert 'property="og:description" content="Plan &amp; notes"' in page.text
    assert "Private body" not in page.text and issued.key not in page.text
    image_path = re.search('property="og:image" content="https://share.example([^"]+)"', page.text)[1]
    image = client.get(image_path)
    assert image.mimetype == "image/jpeg" and Image.open(BytesIO(image.data)).size == (1200, 630)
    tampered = image_path[:-6] + ("00.jpg" if image_path.endswith("ff.jpg") else "ff.jpg")
    assert client.get(tampered).status_code == 404
    assert store.visit_stats(issued.bundle_id, now=BASE).links[0].visits == 0
    regular = client.get(path)
    assert "Private body" in regular.text and image_path in regular.text
    assert regular.content_length == len(regular.data)
    store.revoke(issued.link_id, now=BASE)
    assert client.get(image_path).status_code == 404
    assert "og:image" not in client.get(path, headers={"User-Agent": agent}).text


def test_social_file_and_about(store, tmp_path):
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"%PDF-1.7")
    issued = store.publish(doc, "Report", now=BASE)
    client = create_app(store, now_fn=lambda: BASE, base_url="https://share.example").test_client()
    path = f"/s/{issued.key}/"
    card = client.get(path, headers={"User-Agent": "TelegramBot"})
    assert card.mimetype == "text/html" and "PDF ·" in card.text
    assert "twitter:card" in card.text and doc.read_bytes() not in card.data
    assert client.get(path).data == doc.read_bytes()
    assert "https://share.example/preview/about.jpg" in client.get("/about/").text
    assert client.get("/preview/about.jpg").mimetype == "image/jpeg"


def test_public_card_without_redirect(client):
    page = client.get("/about")
    assert page.status_code == 200 and 'rel="canonical"' in page.text
    for response in (page, client.get("/preview/about.jpg")):
        assert response.cache_control.public and response.cache_control.max_age == 600
    rules = client.get("/robots.txt").text
    assert "Allow: /about" in rules and "Disallow: /admin/" in rules


def test_cached_site_thumbnail_shared_by_owner_and_telegram(store, tmp_path, monkeypatch):
    import re
    from share import thumbnails
    from share.owner_media import preview
    from share.social import render
    client = create_app(store, now_fn=lambda: BASE, base_url="https://share.example").test_client()
    issued = store.publish(site(tmp_path, "landing", {"index.html": b"<h1>Test</h1>"}), "Test", now=BASE)
    image = render("Мини-сайт", "Test cover", "")
    monkeypatch.setattr(thumbnails, "render", lambda main, root: image)
    thumbnails.refresh(store, "https://share.example", False, {})
    html = client.get(f"/s/{issued.key}/", headers={"User-Agent": "TelegramBot"}).text
    url = re.search('property="og:image" content="https://share.example([^"]+)"', html)[1]
    assert client.get(url).data == preview(store, issued.bundle_id).body == image
    store.revoke(issued.link_id, now=BASE)
    assert client.get(url).status_code == 404
