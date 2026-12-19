import io
import tarfile
from dataclasses import replace
from urllib.parse import urlsplit

import pytest
from cryptography.fernet import Fernet
from starlette.testclient import TestClient
from test_mcp_http import make_settings

from share.owner_auth import OWNER_ORIGIN, OwnerAuth
from share.owner_http import COOKIE, create_owner_app
from share.tokens import SCOPES

HEADERS = {"Origin": OWNER_ORIGIN, "X-Share-Owner": "1"}


@pytest.fixture
def env(tmp_path):
    vault = tmp_path / "key"
    vault.write_bytes(Fernet.generate_key())
    settings = make_settings(
        tmp_path, owner_enabled=True, owner_mode="isolated", link_vault_key_file=vault
    )
    store = settings.open_store()
    file = tmp_path / "demo.txt"
    file.write_text("demo")
    issued = store.publish(file, "<img onerror=alert(1)>")
    auth = OwnerAuth(settings.db_path)
    token, _ = settings.open_tokens().issue("demo", SCOPES)
    secret = urlsplit(auth.issue(token.id)["url"]).fragment
    with TestClient(create_owner_app(settings), base_url=OWNER_ORIGIN) as client:
        yield client, settings, issued, secret


def login(client, secret):
    client.headers.update(HEADERS)
    response = client.post("/api/login", json={"secret": secret})
    assert response.status_code == 200
    return response


def test_private_host_and_cookie(env):
    c, settings, issued, secret = env
    assert c.get("/").status_code == 404
    assert c.get("/login").status_code == 200
    assert c.get("/login", headers={"Host": "share.example"}).status_code == 404
    assert c.get("/mcp").status_code == 404
    assert c.post("/api/login", json={"secret": secret}).status_code == 403
    response = login(c, secret)
    for attr in [COOKIE, "Secure", "HttpOnly", "SameSite=lax", "Max-Age=1209600"]:
        assert attr in response.headers["set-cookie"]
    assert c.get("/").status_code == 200
    data = c.get("/api/catalog")
    assert data.status_code == 200 and issued.key not in data.text
    assert "no-store" in data.headers["cache-control"]
    assert data.json()["publications"][0]["id"] == issued.bundle_id
    assert (
        c.get("/api/preview/" + issued.bundle_id)
        .headers["content-type"]
        .startswith("image/")
    )
    device = c.get("/api/sessions").json()["current"]
    assert c.post("/api/logout", json={"id": device}).status_code == 200
    assert c.get("/").status_code == 404
    assert c.post("/api/login", json={"secret": secret}).status_code == 403
    disabled = create_owner_app(replace(settings, owner_enabled=False))
    with TestClient(disabled, base_url=OWNER_ORIGIN) as other:
        assert other.get("/login").status_code == 404


def test_actions_and_csrf(env):
    c, _settings, issued, secret = env
    login(c, secret)
    action = {
        "action": "reveal",
        "bundle_id": issued.bundle_id,
        "link_id": issued.link_id,
    }
    for bad in [{"Origin": "https://share.example.org"}, {"X-Share-Owner": "0"}]:
        assert c.post("/api/action", headers=bad, json=action).status_code == 403
    assert issued.key in c.post("/api/action", json=action).json()["url"]
    action.update(action="rotate", request_id="rotation")
    assert c.post("/api/action", json=action).json()["ok"]
    assert c.post("/api/action", json=action).json()["ok"]
    assert c.post("/api/action", json={"action": "drop"}).status_code == 400
    assert c.post("/api/action", content=b"a" * 17000).status_code == 413


def test_owner_update_and_unsafe_site(env):
    c, _settings, issued, secret = env
    login(c, secret)

    def replace_files(files):
        return c.post("/api/update", data={"bundle_id": issued.bundle_id}, files=files)

    assert (
        replace_files({"files": ("index.html", b"<script>bad()</script>")}).status_code
        == 400
    )
    assert replace_files({"files": ("demo.txt", b"new")}).status_code == 200
    items = [
        ("files", ("site/index.html", b'<img src="pic.png">')),
        ("files", ("site/pic.png", b"pic")),
    ]
    assert replace_files(items).status_code == 200
    assert c.get("/api/catalog").json()["publications"][0]["main_file"] == "index.html"
    assert replace_files({"files": ("../bad", b"x")}).status_code == 400
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        entry = tarfile.TarInfo("doc.txt")
        entry.size = 3
        archive.addfile(entry, io.BytesIO(b"ok!"))
    assert (
        replace_files({"files": ("doc.tar.gz", stream.getvalue())}).status_code == 200
    )
    assert c.get("/api/catalog").json()["publications"][0]["main_file"] == "doc.txt"


def test_rate_and_no_cross_origin_reads(env):
    c, _, _, _ = env
    for _i in range(10):
        assert (
            c.post("/api/login", headers=HEADERS, json={"secret": "bad"}).status_code
            == 403
        )
    assert (
        c.post("/api/login", headers=HEADERS, json={"secret": "bad"}).status_code == 429
    )
    for path in ["/", "/api/catalog", "/login", "/assets/app.js"]:
        r = c.get(path, headers={"Origin": "https://share.example.org"})
        assert "access-control-allow-origin" not in r.headers
        assert r.headers["cross-origin-resource-policy"] == "same-origin"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_private_update_replay_and_caps(env):
    c, settings, issued, secret = env
    login(c, secret)
    body = {"bundle_id": issued.bundle_id, "request_id": "same"}

    def send(filename):
        return c.post("/api/update", data=body, files={"files": (filename, b"data")})

    assert send("first.txt").status_code == 200
    assert send("second.txt").status_code == 400
    assert c.get("/api/catalog").json()["publications"][0]["main_file"] == "first.txt"
    session = OwnerAuth(settings.db_path).authenticate(c.cookies[COOKIE])
    uploads = settings.open_uploads()
    token = session["token_id"]
    assert uploads.usage(token)[0] == 0
    uploads._reserve(token, uploads.now_ts())
    uploads._reserve(token + ":owner:other-session", uploads.now_ts())
    assert send("third.txt").status_code == 429


def test_preview_is_passive_and_does_not_count(env):
    c, settings, issued, secret = env
    login(c, secret)
    url = "/api/preview/" + issued.bundle_id
    preview = c.get(url)
    assert b"<img" not in preview.content and b"&lt;img" in preview.content
    assert "sandbox" in preview.headers["content-security-policy"]
    files = [
        ("files", ("site/index.html", b'<h1>hello</h1><img src="logo.png">')),
        ("files", ("site/logo.png", b"\x89PNG\r\n\x1a\nsynthetic")),
    ]
    assert (
        c.post(
            "/api/update", data={"bundle_id": issued.bundle_id}, files=files
        ).status_code
        == 200
    )
    assert c.get(url).headers["content-type"] == "image/png"
    assert c.get("/api/catalog").json()["publications"][0]["links"][0]["visits"] == 0
    token = OwnerAuth(settings.db_path).authenticate(c.cookies[COOKIE])["token_id"]
    settings.open_tokens().revoke(token)
    assert c.get(url).status_code == 401
    assert c.get("/").status_code == 404


def test_shared_host_routing_cookie_and_logout(tmp_path):
    from share.mcp_http import create_app

    settings = make_settings(tmp_path, owner_enabled=True, owner_mode="shared")
    base = settings.public_base_url
    token, _ = settings.open_tokens().issue("demo", SCOPES)
    auth = OwnerAuth(settings.db_path, base_url=settings.owner_base_url)
    link = urlsplit(auth.issue(token.id)["url"])
    assert link.netloc == "share.example" and link.path == "/admin/login"
    with TestClient(create_app(settings), base_url=base) as c:
        guest = c.get("/admin/", follow_redirects=False)
        assert guest.status_code == 302 and guest.headers["location"] == "/about/"
        assert "no-store" in guest.headers["cache-control"]
        assert c.get("/admin/login").status_code == 200
        assert (
            c.get("/admin/login", headers={"Host": "invalid.example"}).status_code
            == 404
        )
        assert c.get("/admin/mcp").status_code == 404
        headers = {"Origin": base, "X-Share-Owner": "1"}
        response = c.post(
            "/admin/api/login", json={"secret": link.fragment}, headers=headers
        )
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "Path=/admin/" in cookie and "Domain=" not in cookie
        assert "HttpOnly" in cookie and "Secure" in cookie
        for path in [
            "/",
            "/s/test/",
            "/request-access/test",
            "/mcp",
            "/v1/upload",
            "/administrator",
        ]:
            assert "cookie" not in c.build_request("GET", path).headers
        assert c.get("/admin/").status_code == 200
        assert c.get("/admin/assets/app.js").status_code == 200
        assert c.get("/admin/api/catalog").status_code == 200
        assert c.get("/api/catalog").status_code != 200
        assert (
            c.post("/admin/api/logout", json={"id": "all"}, headers=HEADERS).status_code
            == 403
        )
        assert (
            c.post("/admin/api/logout", json={"id": "all"}, headers=headers).status_code
            == 200
        )
        assert "cookie" not in c.build_request("GET", "/admin/").headers
        guest = c.get("/admin/", follow_redirects=False)
        assert guest.status_code == 302 and guest.headers["location"] == "/about/"
        assert "no-store" in guest.headers["cache-control"]


def test_delete_selection_atomic_and_replay(env, tmp_path):
    c, settings, first, secret = env
    store = settings.open_store()
    second = store.publish(tmp_path / "demo.txt", "second")
    other = store.publish(tmp_path / "demo.txt", "other")
    store.reissue(second.bundle_id)
    ids = [first.bundle_id, second.bundle_id]
    action = dict(action="delete_many", request_id="batch", bundle_ids=ids, confirm="delete")
    assert c.post("/api/action", json=action, headers=HEADERS).status_code == 401
    login(c, secret)
    assert c.post("/api/action", json=action, headers={"X-Share-Owner": "0"}).status_code == 403
    assert c.post("/api/action", json=dict(action, confirm=None)).status_code == 400
    for invalid in [[], ids[:1] * 2, [None], ["bad"], ids[0], [f"{i:032x}" for i in range(25)]]:
        assert c.post("/api/action", json=dict(action, bundle_ids=invalid)).status_code == 400
    stale = dict(action, bundle_ids=[first.bundle_id, "0" * 32])
    assert c.post("/api/action", json=stale).status_code == 404
    before = c.get("/api/catalog").json()
    assert len(before["publications"]) == 3 and before["pending"] == 0
    assert c.post("/api/action", json=action).json()["ok"]
    assert c.post("/api/action", json=dict(action, bundle_ids=ids[::-1])).json()["ok"]
    reused = dict(action, bundle_ids=[other.bundle_id])
    assert c.post("/api/action", json=reused).status_code == 400
    after = c.get("/api/catalog").json()
    assert after["pending"] == 2
    assert [p["id"] for p in after["publications"]] == [other.bundle_id]
    assert c.post("/api/action", json=dict(reused, request_id="one")).json()["ok"]
    assert not c.get("/api/catalog").json()["publications"]


def test_requests_private_repeat_and_acknowledge(env):
    c, settings, issued, secret = env
    store = settings.open_store()
    with store._connect() as conn:
        conn.execute("UPDATE links SET active_until_ts=0 WHERE id=?", (issued.link_id,))
    req = store.request_access(issued.link_id, "synthetic_name")
    assert c.get("/api/requests").status_code == 401
    login(c, secret)
    before = c.get("/api/requests")
    assert "synthetic_name" not in before.text and issued.key not in before.text
    item, = before.json()["requests"]
    assert item["unread"] and item["link_id"] == issued.link_id
    store.mark_sent(req.request_id)
    ack = dict(action="request_seen", id=req.request_id, count="1")
    assert c.post("/api/action", json=ack, headers={"X-Share-Owner": "0"}).status_code == 403
    assert c.post("/api/action", json=ack).json()["ok"]
    assert not c.get("/api/requests").json()["requests"][0]["unread"]
    store.request_access(issued.link_id, "synthetic_name")
    assert c.post("/api/action", json=ack).json()["ok"]
    repeat, = c.get("/api/requests").json()["requests"]
    assert repeat["count"] == 2 and repeat["unread"]
    store.revoke(issued.link_id)
    assert c.get("/api/requests").json()["requests"] == []


def test_private_view_active_link_and_assets_without_public_key(env, tmp_path):
    client, settings, issued, secret = env
    store = settings.open_store()
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text('<link rel="stylesheet" href="style.css">')
    (site / "style.css").write_text("body{color:red}")
    link = store.publish(site, "demo")
    url = f"/view/{link.link_id}/"
    assert client.get(url).status_code == 404
    login(client, secret)
    with store._connect() as db:
        db.execute("UPDATE links SET key_ciphertext=NULL")
    for path in [url, url + "index.html"]:
        page = client.get(path)
        assert page.status_code == 200 and "style.css" in page.text
        assert "script-src 'none'" in page.headers["content-security-policy"]
        assert "sandbox" in page.headers["content-security-policy"]
        assert page.headers["cache-control"] == "no-store"
        assert "set-cookie" not in page.headers
    assert client.get(url + "style.css").text == "body{color:red}"
    assert client.get(url + "..%2Fdemo.txt").status_code == 404
    assert client.get(f"/view/{issued.link_id}/").text == "demo"
    for item in client.get("/api/catalog").json()["publications"]:
        assert not item["daily"]
        assert item["links"][0]["visits"] == item["links"][0]["unique_visitors"] == 0
    store.revoke(link.link_id)
    assert client.get(url).status_code == 404
    assert client.get(url + "style.css").status_code == 404
    with store._connect() as db:
        db.execute("UPDATE links SET active_until_ts=0")
    assert client.get(f"/view/{issued.link_id}/").status_code == 404


def test_shared_open_same_address_owner_and_guest(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from test_video_store import Provider, meta

    from share.owner_auth import VIEW_COOKIE
    from share.owner_http import SHARED_COOKIE
    from share.video_store import Videos
    from share.web import create_app

    monkeypatch.setenv("SHARE_VIDEO_PUBLIC", "1")
    vault = tmp_path / "key"
    vault.write_bytes(Fernet.generate_key())
    settings = make_settings(
        tmp_path, owner_enabled=True, owner_mode="shared", link_vault_key_file=vault
    )
    base = settings.public_base_url
    host = urlsplit(base).hostname
    store = settings.open_store()
    demo = tmp_path / "demo.txt"
    demo.write_text("test")
    link = store.publish(demo, "demo")
    videos = Videos(store, base, Provider())
    job = videos.reserve("a", "web", meta())
    videos.tick()
    app = create_app(store, base_url=base, shared_owner=True)
    owner, guest = app.test_client(), app.test_client()
    token, _ = settings.open_tokens().issue("demo", SCOPES)
    auth = OwnerAuth(settings.db_path, base_url=settings.owner_base_url)
    secret = urlsplit(auth.issue(token.id)["url"]).fragment
    headers = {"Origin": base, "X-Share-Owner": "1"}

    def play(c, action="open"):
        return c.post(job["url"], headers={"Origin": base}, json={"action": action})

    with TestClient(create_owner_app(settings), base_url=base) as c:
        route = f"/admin/open/{link.link_id}"
        assert c.get(route).status_code == 404
        assert (
            c.post(
                "/admin/api/login", json={"secret": secret}, headers=headers
            ).status_code
            == 200
        )
        assert c.get("/admin/").status_code == 200
        result = c.get(route, follow_redirects=False)
        url = result.headers["location"]
        assert (
            url
            == c.post(
                "/admin/api/action",
                json={"action": "reveal", "link_id": link.link_id},
                headers=headers,
            ).json()["url"]
        )
        for path in ["/s/", "/v/"]:
            marker = c.cookies.get(VIEW_COOKIE, path=path)
            assert marker and auth.authenticate(marker) is None
            assert (
                SHARED_COOKIE + "="
                not in c.build_request("GET", path).headers["cookie"]
            )
            owner.set_cookie(VIEW_COOKIE, marker, domain=host, path=path)
        assert owner.get(url).data == b"test"
        assert play(owner).json["owner"]
        assert play(owner, "event").status_code == 200
        assert play(owner, "heart").status_code == 403
        with store._connect() as db:
            for table in [
                "link_visits",
                "video_sessions",
                "video_metrics",
                "video_hearts",
            ]:
                assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
        guest.set_cookie(VIEW_COOKIE, marker[:33] + "0" * 64, domain=host)
        assert guest.get(url).data == b"test"
        assert play(guest).json["session"]
        assert (
            c.post("/admin/api/logout", json={"id": "all"}, headers=headers).status_code
            == 200
        )
        assert not c.cookies.get(VIEW_COOKIE, path="/s/")
        assert owner.get(url).data == b"test"
        assert play(owner).json["session"]
        with store._connect() as db:
            assert db.execute("SELECT visits FROM link_visits").fetchone()[0] == 2
            assert db.execute("SELECT entries FROM video_metrics").fetchone()[0] == 2


@pytest.mark.parametrize("filename,body", [("report.txt", b"sample"), ("site/index.html", b"<h1>Test</h1>")])
def test_owner_publish_file_or_folder(env, filename, body):
    c, settings, issued, secret = env
    data = {"request_id": "create-1", "title": "New"}
    files = [("files", (filename, body))]
    assert c.post("/api/publish", data=data, files=files, headers=HEADERS).status_code == 401
    login(c, secret)
    assert c.post("/api/publish", data=data, files=files, headers={"X-Share-Owner": ""}).status_code == 403
    result = c.post("/api/publish", data=data, files=files)
    assert result.status_code == 200 and "url" not in result.json()
    bid = result.json()["bundle_id"]
    assert bid != issued.bundle_id
    assert c.post("/api/publish", data=data, files=files).status_code >= 400
    entries = c.get("/api/catalog").json()["publications"]
    assert len(entries) == 2
    new = next(d for d in entries if d["id"] == bid)
    assert new["title"] == "New" and new["links"][0]["available"]
    assert new["links"][0]["visits"] == 0
    assert settings.open_store().safe_path(bid, new["main_file"]).read_bytes() == body


def test_owner_publish_rejects_active_site(env):
    c, settings, issued, secret = env
    login(c, secret)
    result = c.post("/api/publish", data={"request_id": "create-2", "title": "Unsafe"},
                    files=[("files", ("index.html", b"<script>alert(1)</script>"))])
    assert result.status_code == 400
    assert len(c.get("/api/catalog").json()["publications"]) == 1
