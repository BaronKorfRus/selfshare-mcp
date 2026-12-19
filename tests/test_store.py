import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from share.link_vault import LinkVault
from share.store import (
    ContentConflict,
    NotFound,
    NotInFormWindow,
    RateLimited,
    Store,
    ValidationError,
)

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def make_store(root, **kwargs):
    return Store(
        db_path=root / "share.sqlite3",
        storage_dir=root / "storage",
        **kwargs,
    )


def make_folder(root, files):
    root.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.fixture
def store(tmp_path):
    return make_store(tmp_path)


def at(days=0, seconds=0):
    return BASE + timedelta(days=days, seconds=seconds)


# --- publish / resolve -------------------------------------------------------


def test_publish_folder_creates_active_link(store, tmp_path):
    src = make_folder(
        tmp_path / "site",
        {
            "index.html": b"<h1>hi</h1>",
            "assets/style.css": b"body{color:red}",
            "assets/pic.svg": b"<svg/>",
            "deep/a/b.txt": b"text",
        },
    )

    issued = store.publish(src, "РџСЂРёРјРµСЂ", now=BASE)

    assert issued.bundle_id
    assert issued.link_id
    assert issued.title == "РџСЂРёРјРµСЂ"
    assert issued.main_file == "index.html"
    assert issued.active_until == at(days=30)
    assert issued.retention_until == at(days=60)

    resolved = store.resolve(issued.key, now=BASE)
    assert resolved.state == "active"
    assert resolved.bundle_id == issued.bundle_id
    assert resolved.main_file == "index.html"


def test_publish_single_file_uses_file_as_main(store, tmp_path):
    f = tmp_path / "report.pdf"
    f.write_bytes(b"%PDF-1.4 test")

    issued = store.publish(f, "РћС‚С‡С‘С‚", now=BASE)
    assert issued.main_file == "report.pdf"

    resolved = store.resolve(issued.key, now=BASE)
    assert resolved.state == "active"
    assert resolved.main_file == "report.pdf"


def test_key_has_at_least_128_bits(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    assert len(issued.key) == 22
    assert len(store.reissue(issued.bundle_id, now=BASE).key) == 22


def test_resolve_unknown_key_is_missing(store):
    resolved = store.resolve("no-such-key", now=BASE)
    assert resolved.state == "missing"
    assert resolved.bundle_id is None


def test_duplicate_keys_are_not_stored_plaintext(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    raw = (store.db_path).read_bytes()
    assert issued.key.encode() not in raw


def _cipher(store, link_id):
    with sqlite3.connect(store.db_path) as conn:
        row = conn.execute(
            "SELECT key_ciphertext FROM links WHERE id = ?", (link_id,)
        ).fetchone()
    return row[0]


def test_store_migrates_legacy_database_without_ciphertext(tmp_path):
    key = "synthetic-legacy-key"
    db = tmp_path / "share.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.executescript(
            """
            CREATE TABLE bundles (
                id TEXT PRIMARY KEY, title TEXT NOT NULL,
                main_file TEXT NOT NULL, created_ts REAL NOT NULL
            );
            CREATE TABLE links (
                id TEXT PRIMARY KEY, bundle_id TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE, created_ts REAL NOT NULL,
                active_until_ts REAL NOT NULL, retention_until_ts REAL NOT NULL,
                revoked_ts REAL
            );
            """
        )
        base = BASE.timestamp()
        conn.execute(
            "INSERT INTO bundles(id, title, main_file, created_ts) VALUES(?,?,?,?)",
            ("legacy-bundle", "Legacy", "index.html", base),
        )
        conn.execute(
            "INSERT INTO links(id, bundle_id, key_hash, created_ts, active_until_ts,"
            " retention_until_ts) VALUES(?,?,?,?,?,?)",
            (
                "legacy-link",
                "legacy-bundle",
                Store.hash_key(key),
                base,
                base + 30 * 86400,
                base + 60 * 86400,
            ),
        )

    store = make_store(tmp_path)
    resolved = store.resolve(key, now=at(days=1))
    assert resolved.state == "active"
    assert resolved.link_id == "legacy-link"
    assert _cipher(store, "legacy-link") is None

    # A second open of the same database must not fail on the applied migration.
    make_store(tmp_path)
    assert _cipher(store, "legacy-link") is None


def test_vault_reissue_encrypts_key_and_keeps_public_access(tmp_path):
    vault = LinkVault(Fernet.generate_key())
    public_store = make_store(tmp_path)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    old = public_store.publish(src, "Synthetic", now=BASE)

    vault_store = make_store(tmp_path, vault=vault)
    new = vault_store.reissue(old.bundle_id, now=at(days=1))

    assert new.bundle_id == old.bundle_id
    assert new.key != old.key
    resolved = public_store.resolve(new.key, now=at(days=1))
    assert resolved.state == "active"
    assert resolved.title == old.title
    assert resolved.main_file == old.main_file

    with sqlite3.connect(vault_store.db_path) as conn:
        row = conn.execute(
            "SELECT key_hash, key_ciphertext FROM links WHERE id = ?", (new.link_id,)
        ).fetchone()
    assert row[0] == Store.hash_key(new.key)
    assert row[1] is not None
    assert new.key.encode() not in row[1]
    assert vault.decrypt(row[1]) == new.key
    assert _cipher(vault_store, old.link_id) is None


def test_purge_clears_expired_ciphertext_but_keeps_bundle(tmp_path):
    vault = LinkVault(Fernet.generate_key())
    store = make_store(tmp_path, vault=vault)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    first = store.publish(src, "t", now=BASE)
    second = store.reissue(first.bundle_id, now=at(days=1))

    assert store.purge(now=at(days=29, seconds=86399)) == 0
    assert _cipher(store, first.link_id) is not None
    assert _cipher(store, second.link_id) is not None

    # At the exact active_until boundary the first key is no longer needed,
    # though the bundle stays alive for the second link.
    assert store.purge(now=at(days=30)) == 0
    assert _cipher(store, first.link_id) is None
    assert _cipher(store, second.link_id) is not None
    assert store.status(first.bundle_id, now=at(days=30)).bundle_id == first.bundle_id


def test_revoke_clears_ciphertext_in_the_same_update(tmp_path):
    vault = LinkVault(Fernet.generate_key())
    store = make_store(tmp_path, vault=vault)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    published = store.publish(src, "t", now=BASE)
    assert _cipher(store, published.link_id) is not None

    assert store.revoke(published.link_id, now=at(days=1)) == 1
    assert _cipher(store, published.link_id) is None


# --- expiry boundaries -------------------------------------------------------


def test_access_boundary_exactly_30_days(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)

    assert store.resolve(issued.key, now=at(days=30, seconds=-1)).state == "active"
    assert store.resolve(issued.key, now=at(days=30)).state == "expired"
    assert store.resolve(issued.key, now=at(days=59, seconds=86399)).state == "expired"
    # exactly 60 days: storage window is over, page closed, no form
    assert store.resolve(issued.key, now=at(days=60)).state == "closed"


def test_reissue_creates_new_key_and_keeps_bundle(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    first = store.publish(src, "t", now=BASE)

    second = store.reissue(first.bundle_id, now=at(days=31))
    assert second.bundle_id == first.bundle_id
    assert second.key != first.key
    assert second.active_until == at(days=61)
    assert second.retention_until == at(days=91)

    # old link expired, new link active, materials still stored
    assert store.resolve(first.key, now=at(days=31)).state == "expired"
    assert store.resolve(second.key, now=at(days=31)).state == "active"


def test_reissue_after_purge_is_rejected(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    assert store.purge(now=at(days=60)) == 1

    with pytest.raises(NotFound):
        store.reissue(issued.bundle_id, now=at(days=61))


# --- revoke ------------------------------------------------------------------


def test_revoke_closes_immediately_and_retention_from_revoke(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)

    assert store.revoke(issued.link_id, now=at(days=5)) == 1
    # revoked: closed, no materials and no form
    assert store.resolve(issued.key, now=at(days=5)).state == "closed"
    assert store.resolve(issued.key, now=at(days=6)).state == "closed"
    # cannot request access on a revoked link
    with pytest.raises(NotInFormWindow):
        store.request_access(issued.link_id, "nickname", now=at(days=6))

    # retention counts from revoke: purged at revoke + 30 days
    assert store.purge(now=at(days=34, seconds=86399)) == 0
    assert store.resolve(issued.key, now=at(days=34)).state == "closed"
    assert store.purge(now=at(days=35)) == 1


def test_revoke_is_idempotent_and_unknown_raises(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    assert store.revoke(issued.link_id, now=at(days=1)) == 1
    assert store.revoke(issued.link_id, now=at(days=2)) == 0
    with pytest.raises(NotFound):
        store.revoke("does-not-exist", now=BASE)


# --- multiple links and purge ------------------------------------------------


def test_multiple_links_keep_bundle_until_last_retention(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    first = store.publish(src, "t", now=BASE)
    second = store.reissue(first.bundle_id, now=at(days=1))
    third = store.reissue(first.bundle_id, now=at(days=2))

    # first link retention = day 60, second = day 61, third = day 62
    assert store.purge(now=at(days=60)) == 0
    # links past their own retention are closed, bundle survives for other links
    assert store.resolve(first.key, now=at(days=60)).state == "closed"
    assert store.resolve(third.key, now=at(days=31)).state == "active"
    assert store.resolve(third.key, now=at(days=61)).state == "expired"

    assert store.purge(now=at(days=62)) == 1
    assert store.resolve(first.key, now=at(days=62)).state == "missing"
    assert store.resolve(third.key, now=at(days=62)).state == "missing"


def test_purge_removes_files_and_is_idempotent(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x", "a/b.css": b"y"})
    issued = store.publish(src, "t", now=BASE)
    bundle_dir = store.storage_dir / "bundles" / issued.bundle_id
    assert bundle_dir.is_dir()

    assert store.purge(now=at(days=60)) == 1
    assert not bundle_dir.exists()
    assert store.purge(now=at(days=60)) == 0
    assert store.resolve(issued.key, now=at(days=60)).state == "missing"


# --- upload validation -------------------------------------------------------


def test_symlink_in_source_is_rejected_and_cleaned(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x", "real.txt": b"y"})
    link = src / "link.txt"
    made = False
    try:
        os.symlink(src / "real.txt", link)
        made = True
    except (OSError, NotImplementedError):
        # Windows without the symlink privilege: use a junction instead.
        import subprocess

        target = tmp_path / "junction_target"
        target.mkdir(exist_ok=True)
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
        )
        made = result.returncode == 0
    if not made:
        pytest.skip("cannot create symlinks or junctions on this platform")

    with pytest.raises(ValidationError):
        store.publish(src, "t", now=BASE)

    bundles = store.storage_dir / "bundles"
    assert not bundles.exists() or not any(bundles.iterdir())


def test_oversize_source_is_rejected_and_cleaned(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x" * 64})
    limited = make_store(tmp_path / "limited", max_total_bytes=10)

    with pytest.raises(ValidationError):
        limited.publish(src, "t", now=BASE)

    bundles = limited.storage_dir / "bundles"
    assert not bundles.exists() or not any(bundles.iterdir())


def test_too_many_files_is_rejected(store, tmp_path):
    src = make_folder(
        tmp_path / "site",
        {"index.html": b"x", "a.txt": b"y", "b.txt": b"z"},
    )
    limited = make_store(tmp_path / "limited", max_files=2)
    with pytest.raises(ValidationError):
        limited.publish(src, "t", now=BASE)


def test_folder_without_index_is_rejected(store, tmp_path):
    src = make_folder(tmp_path / "site", {"page.html": b"x"})
    with pytest.raises(ValidationError):
        store.publish(src, "t", now=BASE)


def test_missing_source_is_rejected(store, tmp_path):
    with pytest.raises(ValidationError):
        store.publish(tmp_path / "nope", "t", now=BASE)


# --- safe path resolution ----------------------------------------------------


def test_safe_path_isolates_bundles(store, tmp_path):
    a = store.publish(make_folder(tmp_path / "a", {"index.html": b"a", "a.txt": b"a"}), "A", now=BASE)
    b = store.publish(make_folder(tmp_path / "b", {"index.html": b"b", "b.txt": b"b"}), "B", now=BASE)

    assert store.safe_path(a.bundle_id, "a.txt") is not None
    assert store.safe_path(a.bundle_id, "b.txt") is None
    assert store.safe_path(a.bundle_id, "../b/index.html") is None
    assert store.safe_path(a.bundle_id, "/etc/passwd") is None
    assert store.safe_path(a.bundle_id, "..\\b\\b.txt") is None
    assert store.safe_path(a.bundle_id, "a.txt\x00.png") is None
    assert store.safe_path(b.bundle_id, "b.txt") is not None


# --- access requests ---------------------------------------------------------


def test_request_access_requires_open_form_window(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)

    with pytest.raises(NotInFormWindow):
        store.request_access(issued.link_id, "nickname", now=at(days=1))

    # inside the 30-day storage window after expiry the form is open
    result = store.request_access(issued.link_id, "@nickname", now=at(days=31))
    assert result.username_public == "nickname"
    assert result.deduped is False

    # at/after retention there is no form
    with pytest.raises(NotInFormWindow):
        store.request_access(issued.link_id, "other", now=at(days=60))


def test_repeated_requests_with_same_nick_are_merged(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)

    first = store.request_access(issued.link_id, "nickname", now=at(days=31))
    second = store.request_access(issued.link_id, "NICKNAME", now=at(days=32))
    third = store.request_access(issued.link_id, "@nickname", now=at(days=33))

    assert first.request_id == second.request_id == third.request_id
    assert second.deduped is True

    pending = store.pending_notifications(now=at(days=33))
    assert len(pending) == 1
    assert pending[0].username == "nickname"
    assert pending[0].event_id


def test_request_access_normalises_or_rejects_blank_nick(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    with pytest.raises(ValidationError):
        store.request_access(issued.link_id, "   ", now=at(days=31))
    with pytest.raises(ValidationError):
        store.request_access(issued.link_id, "bad nick!", now=at(days=31))


def test_rate_limit_by_client(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    limited = make_store(
        tmp_path / "limited",
        request_limit_per_client=2,
        request_limit_per_bundle=100,
        request_window_seconds=600,
    )
    # Use the limited store's own publication to keep the DB consistent.
    lim_src = make_folder(tmp_path / "site2", {"index.html": b"x"})
    lim_issued = limited.publish(lim_src, "t", now=BASE)

    limited.request_access(lim_issued.link_id, "nick_one", now=at(days=31), client="1.2.3.4")
    limited.request_access(lim_issued.link_id, "nick_two", now=at(days=31), client="1.2.3.4")
    with pytest.raises(RateLimited):
        limited.request_access(lim_issued.link_id, "nick_three", now=at(days=31), client="1.2.3.4")
    # a different client is still allowed
    limited.request_access(lim_issued.link_id, "nick_three", now=at(days=31), client="5.6.7.8")


def test_rate_limit_by_bundle(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    limited = make_store(
        tmp_path / "limited",
        request_limit_per_client=100,
        request_limit_per_bundle=2,
        request_window_seconds=600,
    )
    lim_src = make_folder(tmp_path / "site2", {"index.html": b"x"})
    lim_issued = limited.publish(lim_src, "t", now=BASE)

    limited.request_access(lim_issued.link_id, "nick_one", now=at(days=31), client="a")
    limited.request_access(lim_issued.link_id, "nick_two", now=at(days=31), client="b")
    with pytest.raises(RateLimited):
        limited.request_access(lim_issued.link_id, "nick_three", now=at(days=31), client="c")


def test_purge_clears_access_requests_and_nicknames(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    store.request_access(issued.link_id, "nickname", now=at(days=31))

    assert store.purge(now=at(days=60)) == 1
    assert store.pending_notifications(now=at(days=60)) == []


def test_expired_form_window_drops_pending_nick(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    store.request_access(issued.link_id, "nickname", now=at(days=31))

    # The per-link form window closes at day 60; purge removes it even when
    # another link keeps the bundle alive.
    store.reissue(issued.bundle_id, now=at(days=50))
    assert store.purge(now=at(days=60)) == 0
    assert store.pending_notifications(now=at(days=60)) == []


# --- status / heartbeat ------------------------------------------------------


def test_status_reports_links_and_states(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    status = store.status(issued.bundle_id, now=at(days=31))
    assert status.bundle_id == issued.bundle_id
    assert len(status.links) == 1
    assert status.links[0].state == "expired"

    with pytest.raises(NotFound):
        store.status("nope", now=BASE)


def test_heartbeat(store):
    assert store.heartbeat_age("worker", now=BASE) is None
    store.beat("worker", now=BASE)
    assert store.heartbeat_age("worker", now=at(seconds=10)) == pytest.approx(10)


# --- admin commands ----------------------------------------------------------


# --- list publications (MCP catalog) ----------------------------------------


def test_list_publications_aggregates_active_and_expired_links(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    first = store.publish(src, "Пример", now=BASE)
    store.reissue(first.bundle_id, now=at(days=31))

    rows = store.list_publications(now=at(days=32))
    assert len(rows) == 1
    row = rows[0]
    assert row.bundle_id == first.bundle_id
    assert row.title == "Пример"
    assert row.main_file == "index.html"
    assert row.state == "active"
    assert row.links == 2
    assert row.active_until == at(days=61)
    assert row.retention_until == at(days=91)


def test_list_publications_expired_state_and_no_links_key(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)

    [row] = store.list_publications(now=at(days=31))
    assert row.state == "expired"
    assert row.active_until == at(days=30)
    assert row.retention_until == at(days=60)
    assert row.links == 1

    payload = json.dumps(
        [
            {
                "id": row.bundle_id,
                "state": row.state,
                "active_until": row.active_until.isoformat(),
                "retention_until": row.retention_until.isoformat(),
            }
        ]
    )
    assert issued.key not in payload
    assert "/s/" not in payload


def test_list_publications_closed_bundle_has_no_active_until(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "t", now=BASE)
    store.revoke(issued.bundle_id, now=at(days=5))

    [row] = store.list_publications(now=at(days=6))
    assert row.state == "closed"
    assert row.active_until is None
    assert row.retention_until == at(days=35)
    assert row.links == 1


def test_list_publications_excludes_expired_retention(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    store.publish(src, "t", now=BASE)

    assert store.list_publications(now=at(days=59, seconds=86399))
    assert store.list_publications(now=at(days=60)) == []


def test_list_active_links_drops_expired_and_revoked_on_one_snapshot(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "T", now=BASE)
    renewed = store.reissue(issued.bundle_id, now=at(days=1))

    active = store.list_active_links(now=at(days=30, seconds=-1))
    assert [row.link_id for row in active] == [issued.link_id, renewed.link_id]
    assert active[0].title == "T"

    # Exactly active_until the first link is out; the renewal still grants access.
    assert [row.link_id for row in store.list_active_links(now=at(days=30))] == [
        renewed.link_id
    ]

    store.revoke(renewed.link_id, now=at(days=2))
    assert [row.link_id for row in store.list_active_links(now=at(days=2))] == [
        issued.link_id
    ]
    assert store.list_active_links(now=at(days=30)) == []


def test_admin_list_links_contract(tmp_path):
    from share import admin

    vault = LinkVault(Fernet.generate_key())
    vault_store = make_store(tmp_path, vault=vault)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = admin.publish(vault_store, str(src), "T", base_url="https://share.example")

    payload = admin.list_links(vault_store, base_url="https://share.example")
    [row] = payload["publications"]
    assert set(row) == {"id", "title", "links"}
    [link] = row["links"]
    assert set(link) == {"id", "active_until", "retention_until", "url"}
    assert link["url"] == issued["url"]


def test_admin_list_links_never_returns_a_partial_catalog(tmp_path):
    from share import admin
    from share.link_vault import VaultError

    vault = LinkVault(Fernet.generate_key())
    store = make_store(tmp_path, vault=vault)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    first = store.publish(src, "First", now=datetime.now(timezone.utc))
    store.publish(
        make_folder(tmp_path / "two", {"index.html": b"y"}),
        "Second",
        now=datetime.now(timezone.utc),
    )
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            "UPDATE links SET key_ciphertext = ? WHERE id = ?",
            (b"broken", first.link_id),
        )

    with pytest.raises(admin.CommandError) as caught:
        admin.list_links(store, base_url="https://share.example")
    assert caught.value.code == "unavailable"

    no_vault = make_store(tmp_path / "plain")
    with pytest.raises(admin.CommandError) as caught:
        admin.list_links(no_vault)
    assert caught.value.code == "unavailable"
    assert isinstance(caught.value.__cause__, VaultError)


# --- import a known link address --------------------------------------------


def _link_row(store, link_id):
    with sqlite3.connect(store.db_path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM links WHERE id = ?", (link_id,)).fetchone()


def test_import_key_is_idempotent_and_keeps_the_row(tmp_path):
    vault = LinkVault(Fernet.generate_key())
    plain = make_store(tmp_path)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = plain.publish(src, "T", now=datetime.now(timezone.utc))
    store = make_store(tmp_path, vault=vault)
    before = dict(_link_row(store, issued.link_id))
    assert before["key_ciphertext"] is None

    assert store.import_key(issued.key) == ("imported", issued.link_id)
    after = dict(_link_row(store, issued.link_id))
    assert after["key_hash"] == before["key_hash"] == Store.hash_key(issued.key)
    assert after["active_until_ts"] == before["active_until_ts"]
    assert after["retention_until_ts"] == before["retention_until_ts"]
    assert vault.decrypt(after["key_ciphertext"]) == issued.key

    assert store.import_key(issued.key) == ("already_present", issued.link_id)
    again = dict(_link_row(store, issued.link_id))
    assert again["key_ciphertext"] == after["key_ciphertext"]
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 1


def test_import_key_leaves_unknown_expired_and_revoked_rows_untouched(tmp_path):
    vault = LinkVault(Fernet.generate_key())
    plain = make_store(tmp_path)
    store = make_store(tmp_path, vault=vault)
    src = make_folder(tmp_path / "site", {"index.html": b"x"})

    assert store.import_key("unknown-key") == ("not_found", None)

    expired = plain.publish(src, "Old", now=BASE)
    assert store.import_key(expired.key) == ("not_active", expired.link_id)
    assert _link_row(store, expired.link_id)["key_ciphertext"] is None

    revoked = plain.publish(src, "Closed", now=datetime.now(timezone.utc))
    plain.revoke(revoked.link_id, now=datetime.now(timezone.utc))
    assert store.import_key(revoked.key) == ("not_active", revoked.link_id)
    assert _link_row(store, revoked.link_id)["key_ciphertext"] is None


def test_import_cli_takes_one_address_from_stdin_and_never_echoes_it(
    tmp_path, monkeypatch, capsys
):
    from share import link_vault

    key = Fernet.generate_key()
    vault_file = tmp_path / "link.key"
    vault_file.write_bytes(key)
    store = make_store(tmp_path)
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"x"}),
        "T",
        now=datetime.now(timezone.utc),
    )
    address = f"https://share.example/s/{issued.key}/"
    for name, value in (
        ("SHARE_DATA_DIR", str(tmp_path)),
        ("SHARE_DB_PATH", str(store.db_path)),
        ("SHARE_STORAGE_DIR", str(store.storage_dir)),
        ("SHARE_PUBLIC_BASE_URL", "https://share.example"),
        ("SHARE_LINK_VAULT_KEY_FILE", str(vault_file)),
    ):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(address + "\n"))

    assert link_vault.main(["import-link"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first == {"ok": True, "status": "imported", "link_id": issued.link_id}

    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(address + "\n"))
    assert link_vault.main(["import-link"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["status"] == "already_present"
    assert second["link_id"] == issued.link_id

    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 1


def test_import_cli_rejects_foreign_or_malformed_addresses(tmp_path, monkeypatch, capsys):
    from share import link_vault

    key = Fernet.generate_key()
    vault_file = tmp_path / "link.key"
    vault_file.write_bytes(key)
    store = make_store(tmp_path)
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"x"}),
        "T",
        now=datetime.now(timezone.utc),
    )
    for name, value in (
        ("SHARE_DATA_DIR", str(tmp_path)),
        ("SHARE_DB_PATH", str(store.db_path)),
        ("SHARE_STORAGE_DIR", str(store.storage_dir)),
        ("SHARE_PUBLIC_BASE_URL", "https://share.example"),
        ("SHARE_LINK_VAULT_KEY_FILE", str(vault_file)),
    ):
        monkeypatch.setenv(name, value)

    bad = [
        f"https://evil.example/s/{issued.key}/",
        f"https://share.example/s/{issued.key}?download=1",
        f"https://share.example/s/{issued.key}#top",
        "https://share.example/s/not-a-complete-key/",
        f"https://user@share.example/s/{issued.key}/",
    ]
    for address in bad:
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO(address))
        assert link_vault.main(["import-link"]) == 1
        captured = capsys.readouterr()
        assert address not in captured.out + captured.err
        assert issued.key not in captured.out + captured.err

    # The key must come from stdin, never from the command line.
    assert link_vault.main(["import-link", issued.key]) == 1
    captured = capsys.readouterr()
    assert issued.key not in captured.out + captured.err


def test_init_key_creates_once_and_prints_no_secret(tmp_path, capsys, monkeypatch):
    from share import link_vault

    target = tmp_path / "link.key"
    assert link_vault.main(["init-key", "--path", str(target)]) == 0
    assert target.exists()
    assert len(target.read_bytes()) == 44
    captured = capsys.readouterr()
    assert target.read_bytes().decode() not in captured.out + captured.err

    before = target.read_bytes()
    assert link_vault.main(["init-key", "--path", str(target)]) == 1
    assert target.read_bytes() == before
    assert "already exists" in capsys.readouterr().out


# --- visit statistics --------------------------------------------------------


def _visit_rows(store):
    with sqlite3.connect(store.db_path) as conn:
        visits = conn.execute(
            "SELECT link_id, visits, unique_visitors FROM link_visits ORDER BY link_id"
        ).fetchall()
        visitors = conn.execute(
            "SELECT link_id, COUNT(*) FROM link_visitors GROUP BY link_id ORDER BY link_id"
        ).fetchall()
    return visits, visitors


def test_record_visit_counts_visits_and_unique_visitors(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "T", now=BASE)
    renewed = store.reissue(issued.bundle_id, now=at(days=1))

    assert store.record_visit(issued.link_id, "synthetic-browser-a", now=at(days=1)) is True
    assert store.record_visit(issued.link_id, "synthetic-browser-a", now=at(days=1)) is True
    assert store.record_visit(issued.link_id, "synthetic-browser-b", now=at(days=1)) is True
    assert store.record_visit(renewed.link_id, "synthetic-browser-a", now=at(days=1)) is True

    stats = store.visit_stats(issued.bundle_id, now=at(days=1))
    assert stats.title == "T"
    by_link = {link.link_id: link for link in stats.links}
    assert (by_link[issued.link_id].visits, by_link[issued.link_id].unique_visitors) == (3, 2)
    assert by_link[issued.link_id].state == "active"
    # The same browser on another link of the bundle is a separate visitor.
    assert (by_link[renewed.link_id].visits, by_link[renewed.link_id].unique_visitors) == (1, 1)

    raw = store.db_path.read_bytes()
    assert b"synthetic-browser-a" not in raw
    assert b"synthetic-browser-b" not in raw


def test_record_visit_is_atomic_for_parallel_same_browser(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "T", now=BASE)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: store.record_visit(
                    issued.link_id, "parallel-browser", now=at(days=1)
                ),
                range(6),
            )
        )

    assert all(results)
    [link] = store.visit_stats(issued.bundle_id, now=at(days=1)).links
    assert link.visits == 6
    assert link.unique_visitors == 1


def test_record_visit_ignores_expired_revoked_and_unknown_links(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = store.publish(src, "T", now=BASE)
    renewed = store.reissue(issued.bundle_id, now=at(days=1))
    store.revoke(renewed.link_id, now=at(days=2))

    assert store.record_visit(issued.link_id, "browser", now=at(days=30)) is False
    assert store.record_visit(renewed.link_id, "browser", now=at(days=2)) is False
    assert store.record_visit("missing-link", "browser", now=at(days=2)) is False

    for link in store.visit_stats(issued.bundle_id, now=at(days=2)).links:
        assert (link.visits, link.unique_visitors) == (0, 0)


def test_visit_stats_reports_zero_for_unvisited_and_rejects_unknown(store, tmp_path):
    issued = store.publish(make_folder(tmp_path / "site", {"index.html": b"x"}), "T", now=BASE)

    stats = store.visit_stats(issued.bundle_id, now=at(days=1))
    [link] = stats.links
    assert link.link_id == issued.link_id
    assert link.state == "active"
    assert (link.visits, link.unique_visitors) == (0, 0)

    with pytest.raises(NotFound):
        store.visit_stats("does-not-exist", now=at(days=1))


def test_purge_removes_stats_of_expired_link_but_keeps_bundle(store, tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    first = store.publish(src, "T", now=BASE)
    second = store.reissue(first.bundle_id, now=at(days=1))
    store.record_visit(first.link_id, "browser-a", now=at(days=2))
    store.record_visit(second.link_id, "browser-b", now=at(days=2))

    assert store.purge(now=at(days=59, seconds=86399)) == 0
    visits, visitors = _visit_rows(store)
    assert {row[0] for row in visits} == {first.link_id, second.link_id}
    assert {row[0] for row in visitors} == {first.link_id, second.link_id}

    # At its exact retention boundary the first link's counters go away,
    # though the bundle stays alive for the second link.
    assert store.purge(now=at(days=60)) == 0
    visits, visitors = _visit_rows(store)
    assert {row[0] for row in visits} == {second.link_id}
    assert {row[0] for row in visitors} == {second.link_id}
    assert store.status(first.bundle_id, now=at(days=60)).bundle_id == first.bundle_id
    assert [
        link.link_id
        for link in store.visit_stats(first.bundle_id, now=at(days=60)).links
    ] == [second.link_id]


# --- content replacement -----------------------------------------------------


def _bundle_rows(store):
    with sqlite3.connect(store.db_path) as conn:
        conn.row_factory = sqlite3.Row
        bundles = [dict(row) for row in conn.execute("SELECT * FROM bundles ORDER BY id")]
        links = [
            dict(row)
            for row in conn.execute(
                "SELECT id, bundle_id, key_hash, created_ts, active_until_ts,"
                " retention_until_ts, revoked_ts, key_ciphertext FROM links ORDER BY id"
            )
        ]
        cleanup = [
            row[0] for row in conn.execute("SELECT content_dir FROM content_cleanup ORDER BY content_dir")
        ]
    return bundles, links, cleanup


def test_switch_content_keeps_ids_links_hashes_ciphertext_and_stats(tmp_path):
    vault = LinkVault(Fernet.generate_key())
    store = make_store(tmp_path, vault=vault)
    src = make_folder(
        tmp_path / "site", {"index.html": b"<h1>v1</h1>", "old.txt": b"gone"}
    )
    issued = store.publish(src, "T", now=BASE)
    renewed = store.reissue(issued.bundle_id, now=at(days=1))
    store.record_visit(issued.link_id, "browser", now=at(days=1))

    bundles_before, links_before, _ = _bundle_rows(store)
    stats_before = store.visit_stats(issued.bundle_id, now=at(days=1))
    new_dir = "content-v2-synthetic"
    (store.bundles_dir / new_dir).mkdir()
    (store.bundles_dir / new_dir / "index.html").write_bytes(b"<h1>v2</h1>")

    previous = store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=2),
    )
    assert previous == issued.bundle_id

    for key in (issued.key, renewed.key):
        resolved = store.resolve(key, now=at(days=2))
        assert resolved.state == "active"
        assert resolved.content_dir == new_dir
        assert resolved.main_file == "index.html"
        current = resolved.content_dir or resolved.bundle_id
        assert store.safe_path(current, "index.html").read_bytes() == b"<h1>v2</h1>"
        assert store.safe_path(current, "old.txt") is None

    bundles_after, links_after, cleanup = _bundle_rows(store)
    assert [row["id"] for row in bundles_after] == [row["id"] for row in bundles_before]
    assert links_after == links_before
    assert bundles_after[0]["title"] == "T"
    assert bundles_after[0]["created_ts"] == bundles_before[0]["created_ts"]
    assert store.visit_stats(issued.bundle_id, now=at(days=1)) == stats_before
    assert cleanup == [issued.bundle_id]

    assert store.cleanup_content_dirs() == 1
    assert not (store.bundles_dir / issued.bundle_id).exists()
    assert _bundle_rows(store)[2] == []


def test_switch_content_rejects_a_changed_pointer_and_closed_publication(store, tmp_path):
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"v1"}), "T", now=BASE
    )
    new_dir = "content-race"
    (store.bundles_dir / new_dir).mkdir()

    with pytest.raises(ContentConflict):
        store.switch_content(
            issued.bundle_id,
            content_dir=new_dir,
            main_file="index.html",
            expected_dir="some-other-dir",
            now=at(days=1),
        )
    assert store.resolve(issued.key, now=at(days=1)).content_dir is None

    store.revoke(issued.bundle_id, now=at(days=2))
    with pytest.raises(NotFound):
        store.switch_content(
            issued.bundle_id,
            content_dir=new_dir,
            main_file="index.html",
            expected_dir=issued.bundle_id,
            now=at(days=2),
        )


def test_cleanup_keeps_the_record_when_the_directory_cannot_be_removed(
    store, tmp_path, monkeypatch
):
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"v1"}), "T", now=BASE
    )
    new_dir = "content-new"
    (store.bundles_dir / new_dir).mkdir()
    (store.bundles_dir / new_dir / "index.html").write_bytes(b"v2")
    store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=1),
    )

    import shutil as shutil_module

    real = shutil_module.rmtree
    fail = {"on": True}

    def flaky(path, ignore_errors=False):
        if fail["on"] and Path(path).name == issued.bundle_id:
            return
        return real(path, ignore_errors=ignore_errors)

    monkeypatch.setattr("share.store.shutil.rmtree", flaky)
    assert store.cleanup_content_dirs() == 0
    assert (store.bundles_dir / issued.bundle_id).exists()
    assert _bundle_rows(store)[2] == [issued.bundle_id]

    fail["on"] = False
    assert store.cleanup_content_dirs() == 1
    assert not (store.bundles_dir / issued.bundle_id).exists()
    assert _bundle_rows(store)[2] == []


def test_switch_content_queue_survives_restart(store, tmp_path):
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"v1"}), "T", now=BASE
    )
    new_dir = "content-new"
    (store.bundles_dir / new_dir).mkdir()
    store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=1),
    )

    restarted = make_store(tmp_path)
    assert restarted.cleanup_content_dirs() == 1
    assert not (restarted.bundles_dir / issued.bundle_id).exists()


def test_purge_removes_the_current_content_directory(store, tmp_path):
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"v1"}), "T", now=BASE
    )
    new_dir = "content-current"
    (store.bundles_dir / new_dir).mkdir()
    store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=1),
    )
    store.cleanup_content_dirs()

    assert store.purge(now=at(days=60)) == 1
    assert not (store.bundles_dir / new_dir).exists()
    assert store.resolve(issued.key, now=at(days=60)).state == "missing"


def test_admin_list_publications_contract(store, tmp_path):
    from share import admin

    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    issued = admin.publish(store, str(src), "T", base_url="https://share.example")

    payload = admin.list_publications(store)
    assert payload["ok"] is True
    [row] = payload["publications"]
    assert set(row) == {
        "id",
        "title",
        "main_file",
        "created_at",
        "state",
        "active_until",
        "retention_until",
        "links",
    }
    assert row["id"] == issued["id"]
    assert row["state"] == "active"
    assert issued["url"].split("/s/")[1].rstrip("/") not in json.dumps(payload)


def test_admin_list_cli(store, tmp_path, monkeypatch, capsys):
    from share import admin

    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    admin.publish(store, str(src), "t", base_url="")
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(store.db_path))
    monkeypatch.setenv("SHARE_STORAGE_DIR", str(store.storage_dir))
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(""))

    code = admin.main(["list"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert len(payload["publications"]) == 1


def test_admin_publish_returns_structured_link(store, tmp_path):
    from share import admin

    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    result = admin.publish(store, str(src), "РџСЂРёРјРµСЂ", base_url="https://share.example")
    assert result["ok"] is True
    assert result["id"]
    assert result["url"].startswith("https://share.example/s/")
    assert result["active_until"] and result["retention_until"]


def test_admin_failed_publish_raises_without_link(store, tmp_path):
    from share import admin

    with pytest.raises(admin.CommandError):
        admin.publish(store, str(tmp_path / "missing"), "t")


def test_admin_lifecycle_commands(store, tmp_path):
    from share import admin

    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    published = admin.publish(store, str(src), "t", base_url="")
    bundle_id = published["id"]

    info = admin.status(store, bundle_id)
    assert info["ok"] is True
    assert len(info["links"]) == 1

    revoked = admin.revoke(store, bundle_id)
    assert revoked["revoked"] == 1

    reissued = admin.reissue(store, bundle_id)
    assert reissued["ok"] is True and reissued["id"] == bundle_id

    purged = admin.purge(store)
    assert purged == {"ok": True, "purged": 0}

    with pytest.raises(admin.CommandError):
        admin.status(store, "unknown")


def test_admin_cli_reads_json_from_stdin(store, tmp_path, monkeypatch, capsys):
    from share import admin

    src = make_folder(tmp_path / "site", {"index.html": b"x"})
    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(store.db_path))
    monkeypatch.setenv("SHARE_STORAGE_DIR", str(store.storage_dir))
    monkeypatch.setenv("SHARE_PUBLIC_BASE_URL", "https://share.example")
    monkeypatch.setattr(
        "sys.stdin", __import__("io").StringIO(json.dumps({"source": str(src), "title": "t"}))
    )

    code = admin.main(["publish"])
    out = capsys.readouterr().out
    assert code == 0
    payload = json.loads(out)
    assert payload["ok"] is True
    assert "/s/" in payload["url"]


def test_admin_cli_returns_error_code_on_failure(store, tmp_path, monkeypatch, capsys):
    from share import admin

    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(store.db_path))
    monkeypatch.setenv("SHARE_STORAGE_DIR", str(store.storage_dir))
    monkeypatch.setattr(
        "sys.stdin", __import__("io").StringIO(json.dumps({"source": "nope", "title": "t"}))
    )

    code = admin.main(["publish"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert "url" not in payload


def test_short_and_legacy_links_coexist(store, tmp_path, monkeypatch):
    from share import public_keys
    from share.link_vault import LinkAddressError, parse_link_address

    base = "https://share.example"
    src = make_folder(tmp_path / "legacy", {"index.html": b"demo"})
    with monkeypatch.context() as legacy:
        legacy.setattr(public_keys, "new_key", lambda: "A" * 43)
        old = store.publish(src, "demo", now=BASE)
    new = store.reissue(old.bundle_id, now=BASE)
    for link in (old, new):
        assert parse_link_address(f"{base}/s/{link.key}/", base) == link.key
        assert store.resolve(link.key, now=BASE).state == "active"
    with pytest.raises(LinkAddressError):
        parse_link_address(f"{base}/s/{new.key}x/", base)
    store.revoke(new.link_id, now=BASE)
    assert store.resolve(old.key, now=BASE).state == "active"
