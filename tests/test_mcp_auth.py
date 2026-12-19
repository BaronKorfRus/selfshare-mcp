"""Tokens and MCP entry protection."""

import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from share.tokens import TokenStore, UnknownScope

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(seconds=0):
    return BASE + timedelta(seconds=seconds)


@pytest.fixture
def tokens(tmp_path):
    return TokenStore(tmp_path / "share.sqlite3")


def test_issue_returns_plaintext_once_and_stores_only_hash(tokens):
    record, raw = tokens.issue("this-machine", ["publish", "list", "status", "revoke", "reissue"])
    assert raw and len(raw) >= 32
    assert record.label == "this-machine"
    assert record.scopes == frozenset({"publish", "list", "status", "revoke", "reissue"})

    db = (tokens.db_path).read_bytes()
    assert raw.encode() not in db
    assert hashlib.sha256(raw.encode()).hexdigest().encode() in db

    found = tokens.authenticate(raw)
    assert found is not None
    assert found.id == record.id
    assert found.label == "this-machine"


def test_two_tokens_are_independent(tokens):
    _, air_raw = tokens.issue("air", ["publish", "list"])
    _, watch_raw = tokens.issue("watch", ["list"])

    air = tokens.authenticate(air_raw)
    watch = tokens.authenticate(watch_raw)
    assert air is not None and watch is not None
    assert air.id != watch.id
    assert air.allows("publish") and not air.allows("revoke")
    assert watch.allows("list") and not watch.allows("publish")


def test_unknown_scope_is_rejected(tokens):
    with pytest.raises(UnknownScope):
        tokens.issue("bad", ["publish", "admin"])


def test_links_read_is_a_separate_scope(tokens):
    record, _ = tokens.issue(
        "old-full", ["publish", "list", "status", "revoke", "reissue"]
    )
    assert record.allows("list")
    assert not record.allows("links_read")

    newer, _ = tokens.issue("admin", ["list", "links_read"])
    assert newer.allows("list") and newer.allows("links_read")


def test_unknown_token_is_not_authenticated(tokens):
    tokens.issue("only", ["list"])
    assert tokens.authenticate("not-a-token") is None
    assert tokens.authenticate("") is None


def test_revoked_token_is_rejected_immediately(tokens):
    record, raw = tokens.issue("temp", ["list"])
    assert tokens.authenticate(raw) is not None

    assert tokens.revoke(record.id) is True
    assert tokens.authenticate(raw) is None
    assert tokens.revoke(record.id) is False

    listed = {item.id: item for item in tokens.list()}
    assert listed[record.id].revoked_at is not None


def test_list_never_contains_plaintext_token(tokens):
    _, raw = tokens.issue("machine", ["list"])
    dumped = json.dumps(
        [
            {"id": item.id, "label": item.label, "scopes": sorted(item.scopes)}
            for item in tokens.list()
        ]
    )
    assert raw not in dumped
