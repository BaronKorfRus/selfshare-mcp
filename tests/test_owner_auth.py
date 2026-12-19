import sqlite3
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from urllib.parse import urlsplit

import pytest
from test_mcp_http import Clock, Live, call_tool, issue, make_settings, payload

from share import audit
from share.config import load_settings
from share.mcp_http import create_app
from share.owner_auth import OwnerAuth
from share.tokens import SCOPES, TokenStore


@pytest.fixture
def live(tmp_path, request):
    settings = make_settings(tmp_path, owner_enabled=getattr(request, "param", False))
    server = Live(create_app(settings))
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def owner(tmp_path):
    path = tmp_path / "share.sqlite3"
    tokens = TokenStore(path)
    token, _ = tokens.issue("owner", SCOPES)
    timer = Clock()
    return OwnerAuth(path, now_fn=timer), token.id, timer


def invite(auth, token_id):
    return urlsplit(auth.issue(token_id)["url"]).fragment


def test_single_use_and_absolute_deadlines(owner):
    auth, token, timer = owner
    old = invite(auth, token)
    secret = invite(auth, token)
    assert auth.exchange(old, "Chrome") is None
    timer.advance(900)
    assert auth.exchange(secret, "Chrome") is None
    secret = invite(auth, token)
    timer.advance(899)
    with ThreadPoolExecutor(2) as pool:
        cookies = list(pool.map(lambda _: auth.exchange(secret, "Chrome"), range(2)))
    (cookie,) = filter(None, cookies)
    assert cookie != secret
    assert auth.exchange(secret, "Chrome") is None
    timer.advance(1209599)
    assert auth.authenticate(cookie)["token_id"] == token
    assert auth.sessions()[0]["browser"] == "Chrome"
    timer.advance(1)
    assert auth.authenticate(cookie) is None
    assert auth.sessions() == []
    auth.cleanup()
    with sqlite3.connect(auth.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM owner_sessions").fetchone()[0] == 0


@pytest.mark.parametrize("reason", ["revoked", "reduced", "logout"])
def test_access_lost(owner, reason):
    auth, token, _ = owner
    cookie = auth.exchange(invite(auth, token), "Safari")
    pending = invite(auth, token)
    if reason == "revoked":
        TokenStore(auth.db_path).revoke(token)
    elif reason == "reduced":
        with sqlite3.connect(auth.db_path) as db:
            db.execute("UPDATE mcp_tokens SET scopes = 'admin_login'")
    else:
        auth.revoke("all")
    assert auth.authenticate(cookie) is None
    assert auth.exchange(pending, "Safari") is None
    assert auth.sessions() == []


def test_audit_failure_rolls_back_exchange(owner, monkeypatch):
    auth, token, _ = owner
    secret = invite(auth, token)

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError()

    with monkeypatch.context() as patch:
        patch.setattr(audit, "record", fail)
        with pytest.raises(sqlite3.Error):
            auth.exchange(secret, "Safari")
    assert auth.sessions() == []
    cookie = auth.exchange(secret, "Safari")
    assert OwnerAuth(auth.db_path).authenticate(cookie)
    with sqlite3.connect(auth.db_path) as db:
        dump = "".join(db.iterdump())
    assert secret not in dump
    assert cookie not in dump


def test_disabled_by_default(live, monkeypatch):
    monkeypatch.delenv("SHARE_OWNER_ENABLED", raising=False)
    assert not load_settings().owner_enabled
    monkeypatch.setenv("SHARE_OWNER_ENABLED", "true")
    assert load_settings().owner_enabled
    assert call_tool(live, issue(live, scopes=SCOPES), "owner_login", {}).is_error


@pytest.mark.parametrize("live", [True], indirect=True)
def test_mcp_ownership(live, caplog):
    call = partial(call_tool, live, headers={"Host": "share.example"})
    legacy = issue(live, scopes=[s for s in SCOPES if s != "admin_login"])
    incomplete = issue(live, scopes=["admin_login"])
    full = issue(live, scopes=SCOPES)
    for name, args in [
        ("owner_login", {}),
        ("owner_sessions", {}),
        ("owner_revoke", {"id": "all"}),
    ]:
        assert payload(call(legacy, name, args))["code"] == "forbidden"
    assert payload(call(incomplete, "owner_login", {}))["code"] == "forbidden"
    login = payload(call(full, "owner_login", {}))
    url = login["url"]
    assert url.startswith("https://share.example/admin/login#")
    assert urlsplit(url).fragment not in caplog.text
    assert login["expires_at"].endswith("+03:00")
    auth = OwnerAuth(
        live.state["settings"].db_path, base_url=live.state["settings"].owner_base_url
    )
    cookie = auth.exchange(urlsplit(url).fragment, "Firefox")
    (device,) = payload(call(full, "owner_sessions", {}))["sessions"]
    assert device["id"] == auth.authenticate(cookie)["id"]
    assert payload(call(full, "owner_revoke", {"id": device["id"]}))["ok"]
    assert auth.authenticate(cookie) is None


def test_changing_owner_host_requires_new_login(owner):
    isolated, token_id, timer = owner
    shared = OwnerAuth(
        isolated.db_path, base_url="https://share.example/admin", now_fn=timer
    )
    secret = invite(shared, token_id)
    assert isolated.exchange(secret, "Safari") is None
    cookie = shared.exchange(secret, "Safari")
    assert shared.authenticate(cookie)
    assert isolated.authenticate(cookie) is None
