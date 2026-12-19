"""Administrative action log, token last use, rename and history CLI."""

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from share import audit
from share import tokens as tokens_module
from share.tokens import TokenStore

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(days=0, seconds=0):
    return BASE + timedelta(days=days, seconds=seconds)


@pytest.fixture
def tokens(tmp_path):
    return TokenStore(tmp_path / "share.sqlite3")


def events(path, **kwargs):
    return audit.history(path, limit=kwargs.pop("limit", 50), **kwargs)["events"]


# --- schema and migration ----------------------------------------------------


def test_old_database_is_migrated_and_history_starts_empty(tmp_path):
    path = tmp_path / "share.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE mcp_tokens (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,"
            " label TEXT NOT NULL, scopes TEXT NOT NULL, created_ts REAL NOT NULL,"
            " revoked_ts REAL)"
        )
        conn.execute(
            "INSERT INTO mcp_tokens VALUES('old','hash','legacy','list',1.0,NULL)"
        )
        conn.commit()

    TokenStore(path)
    second = TokenStore(path)

    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(mcp_tokens)")}
        assert "last_used_ts" in columns
        assert conn.execute("SELECT COUNT(*) FROM admin_events").fetchone()[0] == 0
        starts = [
            row[0]
            for row in conn.execute(
                "SELECT value FROM meta WHERE key='audit_started_ts'"
            )
        ]
    [record] = second.list()
    assert record.label == "legacy"
    assert record.last_used_at is None
    assert len(starts) == 1
    assert audit.started_at(path) == audit.started_at(path)
    assert audit.started_at(path) is not None


def test_simultaneous_initialisation_keeps_one_start(tmp_path):
    path = tmp_path / "share.sqlite3"
    barrier = threading.Barrier(4)
    errors = []

    def open_store():
        barrier.wait()
        try:
            TokenStore(path)
        except Exception as exc:  # noqa: BLE001 - collected for the assertion
            errors.append(exc)

    threads = [threading.Thread(target=open_store) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    with sqlite3.connect(path) as conn:
        starts = conn.execute(
            "SELECT COUNT(*) FROM meta WHERE key='audit_started_ts'"
        ).fetchone()[0]
    assert starts == 1


# --- token usage -------------------------------------------------------------


def test_authentication_records_last_use_but_revoked_and_wrong_do_not(tokens):
    record, raw = tokens.issue("mac", ["list"], now=at())
    assert tokens.list()[0].last_used_at is None

    assert tokens.authenticate(raw, now=at(seconds=5)).id == record.id
    assert tokens.list()[0].last_used_at == at(seconds=5)
    # A later authentication with an earlier observed time never rewinds it.
    tokens.authenticate(raw, now=at(seconds=1))
    assert tokens.list()[0].last_used_at == at(seconds=5)

    assert tokens.authenticate("not-a-token", now=at(seconds=60)) is None
    tokens.revoke(record.id, now=at(seconds=70))
    assert tokens.authenticate(raw, now=at(seconds=80)) is None
    assert tokens.list()[0].last_used_at == at(seconds=5)


def test_rename_keeps_the_secret_and_records_both_labels(tokens):
    record, raw = tokens.issue("old-name", ["list"])

    assert tokens.rename(record.id, "MacBook") is True
    [renamed] = tokens.list()
    assert renamed.label == "MacBook" and renamed.id == record.id
    assert tokens.authenticate(raw).id == record.id
    assert tokens.rename(record.id, "MacBook") is False
    assert tokens.rename("unknown", "x") is False

    rows = events(tokens.db_path, operation="token.rename")
    changed = next(row for row in rows if row["result"] == "ok")
    repeated = next(row for row in rows if row["result"] == "repeated")
    assert (changed["old_label"], changed["new_label"]) == ("old-name", "MacBook")
    assert (repeated["old_label"], repeated["new_label"]) == ("MacBook", "MacBook")


def test_issue_and_revoke_are_recorded_once(tokens):
    record, raw = tokens.issue("mini", ["list"])
    assert tokens.revoke(record.id) is True
    assert tokens.revoke(record.id) is False

    rows = events(tokens.db_path)
    assert [(row["operation"], row["result"]) for row in rows] == [
        ("token.revoke", "repeated"),
        ("token.revoke", "ok"),
        ("token.issue", "ok"),
    ]
    assert rows[1]["target_id"] == record.id
    assert rows[2]["target_id"] == record.id


def test_history_keeps_control_secrets_out(tokens):
    record, raw = tokens.issue("mac", ["list", "links_read"])
    tokens.authenticate(raw, now=at(seconds=1))
    tokens.rename(record.id, "MacBook")
    tokens.revoke(record.id)

    dumped = json.dumps(events(tokens.db_path))
    assert raw not in dumped
    assert tokens_module.hash_token(raw) not in dumped
    assert "/s/" not in dumped
    assert "token_hash" not in dumped
    assert "label" in dumped


# --- history selection -------------------------------------------------------


def test_history_filters_cursor_and_moscow_time(tmp_path):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    actor = audit.Actor(id="token-1", label="MacBook", source="mcp")
    for index in range(5):
        audit.log(
            path,
            operation="links.read",
            target_type="catalog",
            result="ok",
            actor=actor,
            now=at(seconds=index),
        )
    audit.log(
        path,
        operation="publication.publish",
        target_type="publication",
        target_id="b" * 32,
        result="ok",
        actor=actor,
        now=at(seconds=9),
    )
    # Equal timestamps keep the newest id first.
    audit.log(
        path,
        operation="links.read",
        result="denied",
        reason="missing_scope",
        actor=actor,
        now=at(seconds=9),
    )

    first = audit.history(path, limit=2)
    assert [event["operation"] for event in first["events"]] == [
        "links.read",
        "publication.publish",
    ]
    assert first["events"][0]["result"] == "denied"
    assert first["next_cursor"]

    second = audit.history(path, limit=2, cursor=first["next_cursor"])
    assert [event["result"] for event in second["events"]] == ["ok", "ok"]
    assert len(audit.history(path, limit=10, operation="publication.publish")["events"]) == 1
    assert len(audit.history(path, limit=10, result="denied")["events"]) == 1
    assert len(audit.history(path, limit=10, source="mcp")["events"]) == 7
    assert len(audit.history(path, limit=10, target_id="b" * 32)["events"]) == 1
    assert audit.history(path, limit=10, target_id="b" * 32)["next_cursor"] is None

    event = first["events"][0]
    assert event["at"] == at(seconds=9).isoformat()
    assert event["at_local"] == "2026-01-01T15:00:09+03:00"
    assert event["id"] > first["events"][1]["id"]


# --- owner terminal ----------------------------------------------------------


def test_cli_list_shows_last_use_source_and_start_of_accounting(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "share.sqlite3"
    tokens = TokenStore(path)
    record, raw = tokens.issue("MacBook", ["list"], now=at())
    tokens.authenticate(raw, now=at(seconds=30))
    audit.log(
        path,
        operation="catalog.list",
        result="ok",
        actor=audit.Actor(record.id, "MacBook", "mcp"),
        now=at(seconds=31),
    )
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    code = tokens_module.main(["list"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["ok"] is True
    assert payload["audit_started_at"]
    [row] = payload["tokens"]
    assert row["label"] == "MacBook"
    assert row["last_used_at"] == at(seconds=30).isoformat()
    assert row["last_used_at_local"] == "2026-01-01T15:00:30+03:00"
    assert row["last_action"]["operation"] == "catalog.list"
    assert row["last_action"]["source"] == "mcp"
    assert row["last_action"]["at_local"] == "2026-01-01T15:00:31+03:00"
    assert set(row["scopes"]) == {"list"}


def test_cli_list_says_nothing_for_tokens_without_observations(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "share.sqlite3"
    TokenStore(path).issue("old", ["list"])
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["list"]) == 0
    payload = json.loads(capsys.readouterr().out)
    [row] = payload["tokens"]
    assert row["last_used_at"] is None
    assert row["last_action"] is None


def test_cli_rename_and_history(tmp_path, monkeypatch, capsys):
    path = tmp_path / "share.sqlite3"
    tokens = TokenStore(path)
    record, _ = tokens.issue("old", ["list"])
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["rename", record.id, "--label", "MiniPC"]) == 0
    renamed = json.loads(capsys.readouterr().out)
    assert renamed == {"ok": True, "id": record.id, "renamed": True, "label": "MiniPC"}

    assert tokens_module.main(["history", "--limit", "1"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["ok"] is True
    assert len(first["events"]) == 1
    assert first["events"][0]["operation"] == "token.rename"
    assert first["next_cursor"]

    assert (
        tokens_module.main(
            ["history", "--operation", "token.issue", "--cursor", first["next_cursor"]]
        )
        == 0
    )
    second = json.loads(capsys.readouterr().out)
    assert [event["operation"] for event in second["events"]] == ["token.issue"]


def test_cli_history_rejects_an_unknown_result(tmp_path, monkeypatch, capsys):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["history", "--result", "maybe"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False


def test_cli_rename_requires_a_label(tmp_path, monkeypatch, capsys):
    path = tmp_path / "share.sqlite3"
    record, _ = TokenStore(path).issue("old", ["list"])
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["rename", record.id, "--label", "  "]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


# --- period, actor and safe identifiers --------------------------------------


def test_history_filters_by_actor_and_period(tmp_path):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    mac = audit.Actor(id="token-mac", label="MacBook", source="mcp")
    mini = audit.Actor(id="token-mini", label="MiniPC", source="mcp")
    for actor, day in ((mac, 1), (mini, 2), (mac, 3)):
        audit.log(
            path,
            operation="catalog.list",
            actor=actor,
            now=at(days=day),
        )

    def at_day(day):
        return at(days=day)

    assert [
        event["actor_label"]
        for event in audit.history(path, limit=10, actor_id="token-mac")["events"]
    ] == ["MacBook", "MacBook"]
    page = audit.history(
        path, limit=10, since=at_day(2), until=at_day(3)
    )
    assert [event["at"] for event in page["events"]] == [at(days=2).isoformat()]
    assert len(audit.history(path, limit=10, since=at_day(3))["events"]) == 1


def test_only_internal_identifiers_are_stored(tmp_path):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    actor = audit.Actor(id="token-mac", label="MacBook", source="mcp")
    audit.log(
        path,
        operation="publication.revoke",
        target_type="publication",
        target_id="https://share.example/s/secret-key/",
        actor=actor,
    )
    audit.log(
        path,
        operation="publication.status",
        target_type="publication",
        target_id="arbitrary text with spaces",
        actor=actor,
    )
    # A legacy link key must never pass as an internal id.
    audit.log(
        path,
        operation="publication.revoke",
        target_type="link",
        target_id="A" * 21 + "_" + "b" * 21,
        actor=actor,
    )
    audit.log(
        path,
        operation="publication.status",
        target_type="publication",
        target_id="0123456789abcdef0123456789abcdef",
        actor=actor,
    )

    events = audit.history(path, limit=10)["events"]
    assert events[0]["target_id"] == "0123456789abcdef0123456789abcdef"
    assert events[1]["target_id"] is None
    assert events[2]["target_id"] is None
    assert events[3]["target_id"] is None
    dumped = json.dumps(events)
    assert "secret-key" not in dumped and "/s/" not in dumped


def test_a_label_is_stored_as_one_short_line(tmp_path):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    audit.log(
        path,
        operation="token.rename",
        old_label="line\nbreak\tand   spaces " + "x" * 300,
        new_label="clean",
        actor=audit.Actor(id="token-mac", label="line\nbreak", source="cli"),
    )
    [event] = audit.history(path, limit=10)["events"]
    assert "\n" not in event["old_label"] and "\t" not in event["old_label"]
    assert len(event["old_label"]) <= 120
    assert event["actor_label"] == "line break"


def test_cli_history_accepts_a_period_actor_and_table(tmp_path, monkeypatch, capsys):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    mac = audit.Actor(id="token-mac", label="MacBook", source="mcp")
    mini = audit.Actor(id="token-mini", label="MiniPC", source="mcp")
    audit.log(path, operation="catalog.list", actor=mac, now=at(days=1))
    audit.log(path, operation="links.read", actor=mini, now=at(days=2))
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["history", "--actor", "token-mini"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [event["operation"] for event in payload["events"]] == ["links.read"]

    assert (
        tokens_module.main(
            ["history", "--since", "2026-01-02", "--until", "2026-01-02"]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    # 12:00 UTC is 15:00 in Moscow, so day 1 is 2 January there.
    assert [event["operation"] for event in payload["events"]] == ["catalog.list"]
    assert payload["events"][0]["at_local"].startswith("2026-01-02T15:")

    assert tokens_module.main(["history", "--format", "table"]) == 0
    table = capsys.readouterr().out
    header = [cell.strip() for cell in table.splitlines()[0].strip("|").split("|")]
    assert header[:3] == ["ID", "Время (МСК)", "Источник"]
    assert "2026-01-02 15:00:00" in table
    assert "token-mini" not in table
    assert "MacBook" in table and "MiniPC" in table


def test_cli_history_reports_bad_dates_and_formats(tmp_path, monkeypatch, capsys):
    path = tmp_path / "share.sqlite3"
    TokenStore(path)
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    for arguments in (
        ["history", "--since", "02.01.2026"],
        ["history", "--until", "2026-13-40"],
        ["history", "--format", "xml"],
    ):
        assert tokens_module.main(arguments) == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False


# --- owner terminal: revoke, source, secret-like labels ---------------------


def test_cli_revoke_keeps_old_fields_and_adds_label_and_last_use(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "share.sqlite3"
    tokens = TokenStore(path)
    record, raw = tokens.issue("MacBook", ["list"], now=at())
    tokens.authenticate(raw, now=at(seconds=30))
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["revoke", record.id]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["id"] == record.id
    assert payload["revoked"] is True
    assert payload["label"] == "MacBook"
    assert payload["last_used_at"] == at(seconds=30).isoformat()

    assert tokens_module.main(["revoke", record.id]) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert repeated["revoked"] is False


def test_token_commands_are_recorded_as_cli(tmp_path, monkeypatch, capsys):
    path = tmp_path / "share.sqlite3"
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(path))

    assert tokens_module.main(["issue", "--label", "MacBook", "--scope", "list"]) == 0
    capsys.readouterr()
    assert tokens_module.main(["history", "--source", "cli"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [event["operation"] for event in payload["events"]] == ["token.issue"]
    assert {event["source"] for event in payload["events"]} == {"cli"}


def test_a_pasted_secret_as_label_never_reaches_history(tokens):
    secret = "ghp_" + "a" * 36
    record, _ = tokens.issue(secret, ["list"])
    tokens.rename(record.id, "MacBook")
    tokens.rename(record.id, secret)

    dumped = json.dumps(events(tokens.db_path), ensure_ascii=False)
    assert secret not in dumped
    assert audit.HIDDEN in dumped
    # The owner's own card still shows the label they chose.
    assert tokens.list()[0].label == secret


@pytest.mark.parametrize("size", [22, 43, 56])
def test_audit_hides_embedded_link_keys(size):
    assert audit._label("Загрузка " + "x" * size + " запись") == audit.HIDDEN
