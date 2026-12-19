import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet

from share import audit
from share.link_vault import LinkVault, VaultError
from share.owner_store import catalog, mutate, reveal
from share.store import NotFound, Store, ValidationError


@pytest.fixture
def sample(tmp_path):
    store = Store(tmp_path / "db", tmp_path / "data", vault=LinkVault(Fernet.generate_key()))
    source = tmp_path / "sample.txt"
    source.write_bytes(b"123")
    return store, store.publish(source, "sample")


def test_moscow_midnight_and_link_retention(sample):
    store, first = sample
    before = first.active_until.replace(hour=20, minute=59, second=59) - timedelta(days=2)
    after = before + timedelta(seconds=1)
    second = store.reissue(first.bundle_id, now=after)
    for moment in [before, before, after]:
        assert store.record_visit(first.link_id, "visitor", now=moment)
    assert store.record_visit(second.link_id, "visitor", now=after)
    data = catalog(store)
    assert first.key not in json.dumps(data)
    (item,) = data["publications"]
    assert item["size"] == 3
    assert item["daily"] == {
        before.date().isoformat(): 2,
        (after.date() + timedelta(days=1)).isoformat(): 2,
    }
    assert sorted(link["unique_visitors"] for link in item["links"]) == [1, 1]
    store.purge(now=first.retention_until)
    assert list(catalog(store)["publications"][0]["daily"].values()) == [1]


def test_reveal_requires_matching_key_and_audit(sample, monkeypatch):
    store, first = sample
    base = "https://example.test"
    assert reveal(store, first.link_id, base).endswith(first.key + "/")
    assert audit.history(store.db_path)["events"][0]["operation"] == "links.read"

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError()

    with monkeypatch.context() as patch:
        patch.setattr(audit, "record", fail)
        with pytest.raises(sqlite3.Error):
            reveal(store, first.link_id, base)
    for bad in [store.vault.encrypt("wrong"), b"broken", None]:
        with store._connect() as conn:
            conn.execute("UPDATE links SET key_ciphertext=?", (bad,))
        with pytest.raises(VaultError):
            reveal(store, first.link_id, base)


def test_issue_expired_and_replay_after_restart(sample):
    store, first = sample
    at = first.active_until
    with pytest.raises(NotFound):
        reveal(store, first.link_id, "https://example.test", now=at)
    data = catalog(store, now=at)
    assert data["publications"][0]["state"] == "expired"
    args = ("issue", first.bundle_id, None, "issue", None)
    a = mutate(store, *args, now=at)
    restarted = Store(store.db_path, store.storage_dir, vault=store.vault)
    assert catalog(restarted)["tracking_since"] == data["tracking_since"]
    assert mutate(restarted, *args, now=at) == a
    assert len(store.status(first.bundle_id, now=at).links) == 2
    assert catalog(store, now=at)["publications"][0]["state"] == "active"


def test_rotate_replay_and_isolation(sample, tmp_path):
    store, first = sample
    other = store.publish(tmp_path / "sample.txt", "other")
    with pytest.raises(NotFound):
        mutate(store, "revoke", first.bundle_id, other.link_id, "cross", "")
    sibling = store.reissue(first.bundle_id)
    args = (store, "rotate", first.bundle_id, first.link_id, "rotate", "")
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: mutate(*args), range(2))
    assert a == b and a["link_id"]
    assert len(store.status(first.bundle_id).links) == 3
    assert store.resolve(first.key).state == "closed"
    assert store.resolve(sibling.key).state == store.resolve(other.key).state == "active"
    with pytest.raises(NotFound):
        reveal(store, first.link_id, "https://example.test")
    with pytest.raises(ValidationError):
        mutate(store, "issue", first.bundle_id, "", "rotate", "")


def test_failed_rotation_rolls_back(sample, monkeypatch):
    store, first = sample

    record = audit.record

    def fail(*args, **kwargs):
        if kwargs["operation"] == "link.rotate":
            raise sqlite3.OperationalError()
        record(*args, **kwargs)

    monkeypatch.setattr(audit, "record", fail)
    with pytest.raises(sqlite3.Error):
        mutate(store, "rotate", first.bundle_id, first.link_id, "retry", "")
    assert store.resolve(first.key).state == "active"
    assert len(store.status(first.bundle_id).links) == 1


def test_delete_and_retry_after_restart(sample, monkeypatch):
    store, first = sample
    bid = first.bundle_id
    store.record_visit(first.link_id, "visitor")
    (store.bundles_dir / "new").mkdir()
    store.switch_content(bid, content_dir="new", main_file="a", expected_dir=bid)
    with pytest.raises(ValidationError):
        mutate(store, "delete", bid, "", "del", "wrong")
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise PermissionError()

        patch.setattr(shutil, "rmtree", fail)
        mutate(store, "delete", bid, "", "del", first.title)
        assert store.cleanup_content_dirs() == 0
    assert catalog(store)["pending"] == 2
    assert store.resolve(first.key).state == "missing"
    with pytest.raises(NotFound):
        store.reissue(bid)
    with store._connect() as conn:
        for table in ("link_visitors", "link_visits", "daily_visits", "links", "bundles"):
            assert not conn.execute(f"SELECT 1 FROM {table}").fetchall()
    restarted = Store(store.db_path, store.storage_dir)
    assert restarted.cleanup_content_dirs() == 2
    assert catalog(restarted)["pending"] == 0


def test_delete_races_issue_and_update(sample):
    store, first = sample
    bid = first.bundle_id

    def race(action):
        try:
            action()
        except NotFound:
            pass

    with ThreadPoolExecutor(4) as pool:
        list(
            pool.map(
                race,
                [
                    lambda: store.reissue(bid),
                    lambda: mutate(store, "issue", bid, "", "issue", ""),
                    lambda: store.switch_content(
                        bid, content_dir="new", main_file="a", expected_dir=bid
                    ),
                    lambda: mutate(store, "delete", bid, "", "del", first.title),
                ],
            )
        )
    assert not catalog(store)["publications"]
    with store._connect() as conn:
        assert not conn.execute("SELECT 1 FROM links").fetchall()
