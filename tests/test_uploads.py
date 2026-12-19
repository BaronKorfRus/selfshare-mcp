"""Upload staging, publish by upload_id, quotas and TTL cleanup."""

import asyncio
import io
import shutil
import tarfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from share.store import Store
from share.uploads import (
    AlreadyPublished,
    InvalidArchive,
    UpdateConflict,
    UpdateTargetNotFound,
    UploadInProgress,
    UploadNotFound,
    UploadQuotaExceeded,
    UploadTooLarge,
    Uploads,
)

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(seconds=0, days=0):
    return BASE + timedelta(seconds=seconds, days=days)


def make_store(root, **kwargs):
    return Store(root / "share.sqlite3", root / "storage", **kwargs)


class Clock:
    """One injectable clock for the whole upload lifecycle."""

    def __init__(self, value=BASE):
        self.value = value

    def __call__(self):
        return self.value

    def set(self, value):
        self.value = value


def make_uploads(store, clock=None, **kwargs):
    return Uploads(store, now_fn=clock or (lambda: BASE), **kwargs)


def folder_tar(files, root="site"):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        directory = tarfile.TarInfo(root)
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        tar.addfile(directory)
        for name, data in files.items():
            info = tarfile.TarInfo(f"{root}/{name}")
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


async def stream(*parts):
    for part in parts:
        yield part


def receive(uploads, token_id, payload, *, now=None, parts=1):
    size = max(1, len(payload) // parts)
    chunks = [payload[i : i + size] for i in range(0, len(payload), size)]
    return asyncio.run(uploads.receive(token_id, stream(*chunks), now=now))


# --- happy path --------------------------------------------------------------


def test_receive_and_publish_creates_bundle(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    payload = folder_tar({"index.html": b"<h1>hi</h1>", "a/b.css": b"body{}"})

    upload_id = receive(uploads, "token-a", payload)
    assert upload_id

    issued = uploads.publish("token-a", upload_id, "Тест", now=at(seconds=10))
    assert issued.title == "Тест"
    assert issued.main_file == "index.html"
    assert store.resolve(issued.key, now=at(seconds=10)).state == "active"

    bundle_dir = store.storage_dir / "bundles" / issued.bundle_id
    assert (bundle_dir / "a" / "b.css").is_file()
    # archive and staging are gone
    assert not any(uploads.uploads_dir.glob("*.tar.gz"))
    assert not any((uploads.uploads_dir / "staging").iterdir())


def test_single_file_archive_publishes_file(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("report.pdf")
        data = b"%PDF-1.4"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    upload_id = receive(uploads, "t", buffer.getvalue())
    issued = uploads.publish("t", upload_id, "pdf", now=BASE)
    assert issued.main_file == "report.pdf"


def test_receive_accepts_unknown_length_chunks(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    payload = folder_tar({"index.html": b"x"})

    upload_id = receive(uploads, "t", payload, parts=5)
    assert uploads.publish("t", upload_id, "t", now=BASE).bundle_id


# --- limits ------------------------------------------------------------------


def test_body_over_limit_is_rejected_without_residue(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, max_upload_bytes=64)
    payload = folder_tar({"index.html": b"x" * 4096})

    with pytest.raises(UploadTooLarge):
        receive(uploads, "t", payload)

    assert not any(uploads.uploads_dir.glob("*.tar.gz"))
    assert uploads.usage("t")[0] == 0


def test_expanded_size_over_limit_leaves_no_staging(tmp_path):
    store = make_store(tmp_path, max_total_bytes=32)
    uploads = make_uploads(store)
    payload = folder_tar({"index.html": b"x" * 1024})

    with pytest.raises(InvalidArchive):
        receive(uploads, "t", payload)

    assert not any(uploads.uploads_dir.glob("*.tar.gz"))
    assert not any((uploads.uploads_dir / "staging").iterdir())


def test_too_many_files_is_rejected(tmp_path):
    store = make_store(tmp_path, max_files=1)
    uploads = make_uploads(store)
    payload = folder_tar({"index.html": b"x", "two.txt": b"y"})

    with pytest.raises(InvalidArchive):
        receive(uploads, "t", payload)


def test_special_entry_type_is_rejected(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        directory = tarfile.TarInfo("site")
        directory.type = tarfile.DIRTYPE
        tar.addfile(directory)
        link = tarfile.TarInfo("site/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "index.html"
        tar.addfile(link)
        info = tarfile.TarInfo("site/index.html")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))

    with pytest.raises(InvalidArchive):
        receive(uploads, "t", buffer.getvalue())


def test_duplicate_path_is_rejected(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for _ in range(2):
            info = tarfile.TarInfo("site/index.html")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))

    with pytest.raises(InvalidArchive):
        receive(uploads, "t", buffer.getvalue())


def test_second_root_is_rejected(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    payload = folder_tar({"index.html": b"x"})
    buffer = io.BytesIO(payload)
    with tarfile.open(fileobj=buffer, mode="r:gz") as source:
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            for member in source.getmembers():
                data = source.extractfile(member).read() if member.isfile() else None
                tar.addfile(member, io.BytesIO(data) if data is not None else None)
            extra = tarfile.TarInfo("other.txt")
            extra.size = 1
            tar.addfile(extra, io.BytesIO(b"y"))
    with pytest.raises(InvalidArchive):
        receive(uploads, "t", out.getvalue())


# --- ownership, TTL, quota ---------------------------------------------------


def test_foreign_or_unknown_upload_is_not_found(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "owner", folder_tar({"index.html": b"x"}))

    with pytest.raises(UploadNotFound):
        uploads.publish("other", upload_id, "t", now=BASE)
    with pytest.raises(UploadNotFound):
        uploads.publish("owner", "no-such-id", "t", now=BASE)


def test_ttl_boundary_is_exact(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, ttl_seconds=3600)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"x"}), now=BASE)

    with pytest.raises(UploadNotFound):
        uploads.publish("t", upload_id, "t", now=at(seconds=3600))
    assert uploads.publish("t", upload_id, "t", now=at(seconds=3599)).bundle_id


def test_token_quota_counts_in_flight_and_releases_after_publish(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, quota_per_token_count=1)
    first = receive(uploads, "t", folder_tar({"index.html": b"a"}))

    with pytest.raises(UploadQuotaExceeded):
        receive(uploads, "t", folder_tar({"index.html": b"b"}))

    uploads.publish("t", first, "t", now=BASE)
    second = receive(uploads, "t", folder_tar({"index.html": b"c"}))
    assert uploads.publish("t", second, "t", now=BASE).bundle_id


def test_token_quota_counts_bytes(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, quota_per_token_bytes=1024, max_upload_bytes=1024)
    receive(uploads, "t", folder_tar({"index.html": b"x"}))

    with pytest.raises(UploadQuotaExceeded):
        receive(uploads, "t", folder_tar({"index.html": b"x"}))


def test_service_quota_is_separate_from_token_quota(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, quota_service_count=1, quota_per_token_count=10)
    receive(uploads, "a", folder_tar({"index.html": b"x"}))

    with pytest.raises(UploadQuotaExceeded):
        receive(uploads, "b", folder_tar({"index.html": b"y"}))


def test_cancelled_transfer_cleans_up(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)

    async def broken():
        yield b"not a tar"
        raise ConnectionError("client went away")

    with pytest.raises(ConnectionError):
        asyncio.run(uploads.receive("t", broken()))

    assert not any(uploads.uploads_dir.glob("*.tar.gz"))
    assert uploads.usage("t")[0] == 0


# --- concurrency and retries -------------------------------------------------


def test_second_publish_while_claimed_is_in_progress(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"x"}), now=BASE)

    assert uploads.claim(upload_id, now=BASE) is not None
    with pytest.raises(UploadInProgress):
        uploads.publish("t", upload_id, "t", now=BASE)


def test_stale_claim_can_be_taken_over(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, claim_seconds=60)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"x"}), now=BASE)
    assert uploads.claim(upload_id, now=BASE) is not None

    issued = uploads.publish("t", upload_id, "t", now=at(seconds=61))
    assert issued.bundle_id


def test_failure_before_commit_rolls_back_and_allows_retry(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"x"}), now=BASE)

    original = Store._issue_with_conn

    def boom(*args, **kwargs):
        raise RuntimeError("db exploded")

    monkeypatch.setattr(Store, "_issue_with_conn", boom)
    with pytest.raises(RuntimeError):
        uploads.publish("t", upload_id, "t", now=BASE)
    monkeypatch.setattr(Store, "_issue_with_conn", original)

    assert store.list_publications(now=BASE) == []
    assert not any((store.storage_dir / "bundles").iterdir())
    # the archive survives, so the same upload_id can be published again
    assert any(uploads.uploads_dir.glob("*.tar.gz"))
    issued = uploads.publish("t", upload_id, "t", now=BASE)
    assert store.resolve(issued.key, now=BASE).state == "active"


def test_repeat_after_commit_reports_existing_bundle(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"x"}))

    issued = uploads.publish("t", upload_id, "t", now=BASE)
    with pytest.raises(AlreadyPublished) as error:
        uploads.publish("t", upload_id, "t", now=BASE)
    assert error.value.bundle_id == issued.bundle_id
    assert store.list_publications(now=BASE)[0].links == 1


# --- replace content ---------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    return make_store(tmp_path)


def publish_bundle(store, tmp_path, name="site", files=None, title="T", now=BASE):
    source = tmp_path / name
    source.mkdir(parents=True, exist_ok=True)
    for filename, data in (files or {"index.html": b"v1"}).items():
        target = source / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return store.publish(source, title, now=now)


def link_rows(store):
    import sqlite3

    with sqlite3.connect(store.db_path) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in conn.execute(
                "SELECT id, bundle_id, key_hash, created_ts, active_until_ts,"
                " retention_until_ts, revoked_ts FROM links ORDER BY id"
            )
        ]


def test_update_replaces_content_and_keeps_publication(store, tmp_path):
    issued = publish_bundle(store, tmp_path, files={"index.html": b"v1", "old.txt": b"old"})
    renewed = store.reissue(issued.bundle_id, now=BASE)
    links_before = link_rows(store)

    uploads = make_uploads(store)
    upload_id = receive(
        uploads, "t", folder_tar({"index.html": b"v2", "new.txt": b"new"}), now=BASE
    )
    result = uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))

    assert result.bundle_id == issued.bundle_id
    assert result.main_file == "index.html"
    content_dir = uploads.bundle_id_for(upload_id)
    assert content_dir != issued.bundle_id

    for key in (issued.key, renewed.key):
        resolved = store.resolve(key, now=at(seconds=10))
        assert resolved.state == "active"
        assert resolved.content_dir == content_dir
        current = resolved.content_dir or resolved.bundle_id
        assert store.safe_path(current, "index.html").read_bytes() == b"v2"
        assert store.safe_path(current, "new.txt").read_bytes() == b"new"
        assert store.safe_path(current, "old.txt") is None

    assert link_rows(store) == links_before
    assert [row.bundle_id for row in store.list_publications(now=at(seconds=10))] == [
        issued.bundle_id
    ]
    assert store.status(issued.bundle_id, now=at(seconds=10)).title == "T"
    # The old directory is gone, the archive and staging are clean.
    assert not (store.storage_dir / "bundles" / issued.bundle_id).exists()
    assert not any(uploads.uploads_dir.glob("*.tar.gz"))
    assert not any((uploads.uploads_dir / "staging").iterdir())
    assert not any(store.staging_dir.iterdir())


def test_update_repeat_returns_the_saved_result(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)

    first = uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))
    second = uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=20))

    assert second == first
    resolved = store.resolve(issued.key, now=at(seconds=20))
    assert store.safe_path(resolved.content_dir, "index.html").read_bytes() == b"v2"


def test_update_rejects_foreign_or_unknown_upload(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "owner", folder_tar({"index.html": b"v2"}), now=BASE)

    with pytest.raises(UploadNotFound):
        uploads.update("other", upload_id, issued.bundle_id, now=at(seconds=10))
    with pytest.raises(UploadNotFound):
        uploads.update("owner", "no-such-upload", issued.bundle_id, now=at(seconds=10))
    assert store.resolve(issued.key, now=at(seconds=10)).content_dir is None


def test_update_without_an_active_link_is_not_found(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    store.revoke(issued.bundle_id, now=at(seconds=1))
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)

    with pytest.raises(UpdateTargetNotFound):
        uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))
    assert store.resolve(issued.key, now=at(seconds=10)).state == "closed"
    assert not (store.storage_dir / "bundles" / uploads.bundle_id_for(upload_id)).exists()


def test_update_with_a_corrupt_archive_keeps_old_content(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)
    (uploads.uploads_dir / f"{upload_id}.tar.gz").write_bytes(b"not an archive")

    with pytest.raises(InvalidArchive):
        uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))

    assert store.resolve(issued.key, now=at(seconds=10)).content_dir is None
    assert not (store.storage_dir / "bundles" / uploads.bundle_id_for(upload_id)).exists()
    # The claim is released and the archive stays for a corrected retry.
    assert uploads._row(upload_id)["state"] == "uploaded"


def test_update_failure_before_commit_rolls_back_and_allows_retry(
    store, tmp_path, monkeypatch
):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)

    original = Store._switch_content_with_conn

    def boom(*args, **kwargs):
        raise RuntimeError("db exploded")

    monkeypatch.setattr(Store, "_switch_content_with_conn", boom)
    with pytest.raises(RuntimeError):
        uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))
    monkeypatch.setattr(Store, "_switch_content_with_conn", original)

    assert store.resolve(issued.key, now=at(seconds=10)).content_dir is None
    assert not (store.storage_dir / "bundles" / uploads.bundle_id_for(upload_id)).exists()
    assert any(uploads.uploads_dir.glob("*.tar.gz"))
    result = uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=11))
    assert result.main_file == "index.html"


def test_update_upload_cannot_target_another_publication(store, tmp_path):
    first = publish_bundle(store, tmp_path, name="one", files={"index.html": b"v1"})
    second = publish_bundle(store, tmp_path, name="two", files={"index.html": b"other"})
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)

    uploads.update("t", upload_id, first.bundle_id, now=at(seconds=10))
    with pytest.raises(UpdateConflict):
        uploads.update("t", upload_id, second.bundle_id, now=at(seconds=10))
    resolved = store.resolve(second.key, now=at(seconds=10))
    assert store.safe_path(
        resolved.content_dir or second.bundle_id, "index.html"
    ).read_bytes() == b"other"


def test_publish_after_update_keeps_already_published(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)
    uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))

    with pytest.raises(AlreadyPublished) as error:
        uploads.publish("t", upload_id, "new", now=at(seconds=11))
    assert error.value.bundle_id == issued.bundle_id


def test_stale_claim_can_be_taken_over_for_update(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store, claim_seconds=60)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)
    assert uploads.claim(upload_id, now=BASE) is not None

    result = uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=61))
    assert result.bundle_id == issued.bundle_id


def test_stale_attempt_cannot_remove_the_winner_directory(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)
    uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))
    final = store.storage_dir / "bundles" / uploads.bundle_id_for(upload_id)

    uploads._cleanup_failed_move(upload_id, final)
    assert final.exists()
    assert store.safe_path(final.name, "index.html").read_bytes() == b"v2"


def test_update_after_commit_checks_owner_and_ttl_for_repeats(store, tmp_path):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store, ttl_seconds=600)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"v2"}), now=BASE)
    uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=10))

    with pytest.raises(UploadNotFound):
        uploads.update("other", upload_id, issued.bundle_id, now=at(seconds=20))
    with pytest.raises(UploadNotFound):
        uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=601))
    saved = uploads.update("t", upload_id, issued.bundle_id, now=at(seconds=599))
    assert saved.main_file == "index.html"


def test_simultaneous_updates_of_one_publication(store, tmp_path, monkeypatch):
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store)
    payloads = {
        "a": receive(uploads, "t", folder_tar({"index.html": b"v2-a"}), now=BASE),
        "b": receive(uploads, "t", folder_tar({"index.html": b"v2-b"}), now=BASE),
    }

    barrier = threading.Barrier(2)
    original = Store._stage

    def slow_stage(self, source, staging):
        barrier.wait(30)
        return original(self, source, staging)

    monkeypatch.setattr(Store, "_stage", slow_stage)
    outcomes = {}

    def run(name, upload_id):
        try:
            outcomes[name] = uploads.update(
                "t", upload_id, issued.bundle_id, now=at(seconds=10)
            )
        except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
            outcomes[name] = exc

    threads = [
        threading.Thread(target=run, args=(name, upload_id))
        for name, upload_id in payloads.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    winners = [
        name for name, value in outcomes.items() if not isinstance(value, BaseException)
    ]
    assert len(winners) == 1
    [loser] = [name for name in outcomes if name != winners[0]]
    assert isinstance(outcomes[loser], UpdateConflict)
    resolved = store.resolve(issued.key, now=at(seconds=10))
    assert store.safe_path(resolved.content_dir, "index.html").read_bytes() == (
        b"v2-a" if winners[0] == "a" else b"v2-b"
    )
    loser_dir = store.storage_dir / "bundles" / uploads.bundle_id_for(payloads[loser])
    assert not loser_dir.exists()


# --- purge -------------------------------------------------------------------


def test_purge_removes_expired_uploads_after_restart(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, ttl_seconds=600)
    first = receive(uploads, "t", folder_tar({"index.html": b"a"}), now=BASE)
    published = receive(uploads, "t", folder_tar({"index.html": b"b"}), now=BASE)
    uploads.publish("t", published, "t", now=BASE)

    restarted = make_uploads(store, ttl_seconds=600)
    report = restarted.purge_expired(now=at(seconds=601))
    assert report["uploads"] >= 2
    assert not any(restarted.uploads_dir.glob("*.tar.gz"))
    # published rows are gone too, so a later repeat is upload_not_found
    with pytest.raises(UploadNotFound):
        restarted.publish("t", published, "t", now=at(seconds=602))
    with pytest.raises(UploadNotFound):
        restarted.publish("t", first, "t", now=at(seconds=602))


def test_purge_skips_active_claim(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, ttl_seconds=600, claim_seconds=600)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"a"}), now=BASE)
    assert uploads.claim(upload_id, now=at(seconds=500)) is not None

    uploads.purge_expired(now=at(seconds=601))
    assert any(uploads.uploads_dir.glob("*.tar.gz"))


def test_purge_removes_orphan_bundle_directory(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, ttl_seconds=600)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"a"}), now=BASE)
    # simulate a crash after moving files but before the bundle row was written
    bundle_id = uploads.bundle_id_for(upload_id)
    orphan = store.storage_dir / "bundles" / bundle_id
    orphan.mkdir(parents=True)
    (orphan / "index.html").write_bytes(b"x")
    uploads.release(upload_id, state="uploaded")

    uploads.purge_expired(now=at(seconds=601))
    assert not orphan.exists()
    assert uploads._row(upload_id) is None


# --- lease, rollback isolation and cleanup ordering --------------------------


def test_stale_publisher_cannot_undo_the_new_owner(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    clock = Clock(BASE)
    uploads = make_uploads(store, clock=clock, claim_seconds=60)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"a"}))

    started = threading.Event()
    resume = threading.Event()
    original = Store._stage
    calls = {"n": 0}

    def slow_stage(self, source, staging):
        calls["n"] += 1
        if calls["n"] == 1:
            started.set()
            assert resume.wait(30)
        return original(self, source, staging)

    monkeypatch.setattr(Store, "_stage", slow_stage)
    outcome = {}

    def run_a():
        try:
            uploads.publish("t", upload_id, "A", now=BASE)
        except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
            outcome["error"] = exc

    thread = threading.Thread(target=run_a)
    thread.start()
    assert started.wait(30), "A never reached staging"

    # A's lease expires; B takes over and publishes.
    clock.set(at(seconds=61))
    issued_b = uploads.publish("t", upload_id, "B")

    resume.set()
    thread.join(30)
    assert not thread.is_alive()

    # A resumed after B's commit: it may only report the existing bundle.
    assert isinstance(outcome.get("error"), AlreadyPublished)
    rows = store.list_publications(now=at(seconds=61))
    assert len(rows) == 1
    assert rows[0].bundle_id == issued_b.bundle_id
    final = store.storage_dir / "bundles" / issued_b.bundle_id
    assert (final / "index.html").read_bytes() == b"a"
    # A did not leave its own staging behind or release B's claim.
    assert not list(uploads.staging_dir.glob(f"*{upload_id}*"))
    assert not list(store.staging_dir.glob(f"*{upload_id}*"))
    with pytest.raises(AlreadyPublished):
        uploads.publish("t", upload_id, "B")


def test_failed_archive_unlink_keeps_reservation_for_worker(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"a"}))
    archive = uploads.uploads_dir / f"{upload_id}.tar.gz"

    original_unlink = Path.unlink

    def failing_unlink(self, *args, **kwargs):
        if self == archive:
            raise OSError("file is busy")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", failing_unlink)
    issued = uploads.publish("t", upload_id, "T", now=BASE)

    assert archive.exists()
    assert uploads.usage("t") == (1, archive.stat().st_size)
    assert store.resolve(issued.key, now=BASE).state == "active"

    monkeypatch.setattr(Path, "unlink", original_unlink)
    report = uploads.purge_expired(now=at(days=1))
    assert report["uploads"] == 1
    assert not archive.exists()
    assert uploads.usage("t")[0] == 0


def test_purge_keeps_the_row_when_staging_removal_fails(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    uploads = make_uploads(store, ttl_seconds=600)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"a"}))

    leftover = uploads.staging_dir / f"extract-{upload_id}-deadbeef"
    leftover.mkdir()
    (leftover / "part").write_bytes(b"x")

    original = shutil.rmtree

    def failing(path, *args, **kwargs):
        if Path(path) == leftover:
            raise OSError("still open")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", failing)
    first = uploads.purge_expired(now=at(seconds=601))
    assert first["uploads"] == 0
    assert uploads._row(upload_id) is not None
    assert leftover.exists()

    monkeypatch.setattr(shutil, "rmtree", original)
    second = uploads.purge_expired(now=at(seconds=602))
    assert second["uploads"] == 1
    assert not leftover.exists()
    assert uploads._row(upload_id) is None


def test_purge_removes_staging_left_without_a_row(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store, ttl_seconds=600)

    loose_extract = uploads.staging_dir / f"extract-{'a' * 32}-cafe"
    loose_validate = uploads.staging_dir / f"validate-{'b' * 32}"
    loose_stage = store.staging_dir / f"upload-{'c' * 32}-cafe"
    for path in (loose_extract, loose_validate, loose_stage):
        path.mkdir(parents=True)

    report = uploads.purge_expired(now=BASE)
    assert report["staging"] == 3
    for path in (loose_extract, loose_validate, loose_stage):
        assert not path.exists()


def test_late_upload_after_worker_reclaim_gets_no_id(tmp_path):
    store = make_store(tmp_path)
    clock = Clock(BASE)
    uploads = make_uploads(store, clock=clock, ttl_seconds=60)
    payload = folder_tar({"index.html": b"a"})

    async def chunks():
        yield payload[:10]
        clock.set(at(seconds=61))
        uploads.purge_expired(now=at(seconds=62))
        yield payload[10:]

    with pytest.raises(UploadNotFound):
        asyncio.run(uploads.receive("t", chunks()))

    assert not list(uploads.uploads_dir.glob("*.tar.gz"))
    assert uploads.usage("t")[0] == 0


def test_failed_publish_keeps_archive_and_releases_only_own_claim(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    clock = Clock(BASE)
    uploads = make_uploads(store, clock=clock)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"a"}))

    original = Store._issue_with_conn

    def boom(*args, **kwargs):
        raise RuntimeError("db exploded")

    monkeypatch.setattr(Store, "_issue_with_conn", boom)
    with pytest.raises(RuntimeError):
        uploads.publish("t", upload_id, "T", now=BASE)
    monkeypatch.setattr(Store, "_issue_with_conn", original)

    row = uploads._row(upload_id)
    assert row["state"] == "uploaded"
    assert row["claim_owner"] is None
    assert uploads.usage("t")[0] == 1
    assert not list(store.storage_dir.joinpath("bundles").iterdir())
    assert uploads.publish("t", upload_id, "T").bundle_id


def test_publish_replaces_an_unregistered_directory_after_a_crash(tmp_path):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    upload_id = receive(uploads, "t", folder_tar({"index.html": b"fresh"}))
    bundle_id = uploads.bundle_id_for(upload_id)

    orphan = store.storage_dir / "bundles" / bundle_id
    orphan.mkdir(parents=True)
    (orphan / "old.html").write_bytes(b"stale")

    issued = uploads.publish("t", upload_id, "T", now=BASE)
    assert issued.bundle_id == bundle_id
    assert (orphan / "index.html").read_bytes() == b"fresh"
    assert not (orphan / "old.html").exists()
    assert len(store.list_publications(now=BASE)) == 1


def test_cleanup_rechecks_current_revision_after_snapshot(store, tmp_path, monkeypatch):
    """Simulate an in-flight update committing after the worker read its list."""
    issued = publish_bundle(store, tmp_path)
    uploads = make_uploads(store, ttl_seconds=600)
    uid = receive(uploads, "t", folder_tar({"index.html": b"v2"}))
    name = uploads.bundle_id_for(uid)
    current = store.bundles_dir / name
    current.mkdir()
    (current / "index.html").write_bytes(b"v2")
    original = uploads._owned_staging

    def commit_update(upload_id):
        with store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            store._switch_content_with_conn(
                db, bundle_id=issued.bundle_id, content_dir=name, main_file="index.html",
                expected_dir=issued.bundle_id, now_ts=at(seconds=599).timestamp(),
            )
            db.execute(
                "UPDATE mcp_uploads SET state='published',published_bundle_id=? WHERE id=?",
                (issued.bundle_id, uid),
            )
        return original(upload_id)

    monkeypatch.setattr(uploads, "_owned_staging", commit_update)
    uploads.purge_expired(now=at(seconds=601))
    assert (current / "index.html").read_bytes() == b"v2"
    uploads._cleanup_failed_move(uid, current)
    assert (current / "index.html").read_bytes() == b"v2"


def test_cleanup_skips_new_staging_after_live_snapshot(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    uploads = make_uploads(store)
    original = Path.iterdir
    late = []

    def start_before_scan(root):
        if root == uploads.staging_dir and not late:
            uid = uploads._reserve("t", BASE.timestamp())
            late.append(root / f"extract-{uid}-cafe")
            late[0].mkdir()
        return original(root)

    monkeypatch.setattr(Path, "iterdir", start_before_scan)
    uploads.purge_expired(now=BASE)
    assert late[0].is_dir()


def test_failed_receive_keeps_archive_accounted_until_removed(tmp_path, monkeypatch):
    uploads = make_uploads(make_store(tmp_path))

    def busy(path, *args, **kwargs):
        raise OSError("file busy")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", busy)
        with pytest.raises(InvalidArchive):
            receive(uploads, "t", b"interrupted")
        assert uploads.usage("t")[0] == 1
        assert list(uploads.uploads_dir.glob("*.tar.gz"))
    assert uploads.purge_expired(now=at(days=1))["uploads"] == 1
    assert uploads.usage("t")[0] == 0
    assert not list(uploads.uploads_dir.glob("*.tar.gz"))


def test_archive_validation_runs_off_event_loop(tmp_path, monkeypatch):
    uploads = make_uploads(make_store(tmp_path))
    caller = threading.get_ident()
    original = Uploads._validate_archive

    def check(self, upload_id):
        assert threading.get_ident() != caller
        original(self, upload_id)

    monkeypatch.setattr(Uploads, "_validate_archive", check)
    receive(uploads, "client", folder_tar({"index.html": b"test"}))
