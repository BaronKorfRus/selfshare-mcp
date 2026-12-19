import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from share.jobs import Notification, NotifierTransientError, run_once
from share.store import RateLimited, Store

BASE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def at(days=0, seconds=0):
    return BASE + timedelta(days=days, seconds=seconds)


def make_folder(root, files):
    root.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "share.sqlite3", tmp_path / "storage")


def publish_expired(store, tmp_path, title="Site", now_expired=at(days=31)):
    issued = store.publish(make_folder(tmp_path / "site", {"index.html": b"x"}), title, now=BASE)
    return issued


class RecordingNotifier:
    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls: list[Notification] = []

    def send(self, notification: Notification) -> bool:
        self.calls.append(notification)
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if outcome == "transient":
                raise NotifierTransientError("temporary")
            if outcome is False:
                return False
            return True
        return True


def test_successful_delivery(store, tmp_path):
    issued = publish_expired(store, tmp_path)
    store.request_access(issued.link_id, "nickname", now=at(days=31))

    notifier = RecordingNotifier()
    report = run_once(store, notifier, now=at(days=31, seconds=5))

    assert report.sent == 1
    assert len(notifier.calls) == 1
    assert notifier.calls[0].username == "nickname"
    assert notifier.calls[0].title == "Site"
    assert notifier.calls[0].event_id
    assert store.pending_notifications(now=at(days=32)) == []


def test_nick_removed_from_queue_after_confirmed_delivery(store, tmp_path):
    issued = publish_expired(store, tmp_path)
    store.request_access(issued.link_id, "nickname", now=at(days=31))
    run_once(store, RecordingNotifier(), now=at(days=31, seconds=5))

    with sqlite3.connect(store.db_path) as conn:
        row = conn.execute("SELECT status, username FROM access_requests").fetchone()
    assert row[0] == "sent"
    assert row[1] is None


def test_retry_after_transient_error_keeps_event_id(store, tmp_path):
    issued = publish_expired(store, tmp_path)
    store.request_access(issued.link_id, "nickname", now=at(days=31))

    notifier = RecordingNotifier(["transient"])
    first = run_once(store, notifier, now=at(days=31, seconds=5))
    assert first.retried == 1
    assert first.sent == 0
    # Still pending, nickname kept until confirmed delivery (retry scheduled).
    with sqlite3.connect(store.db_path) as conn:
        row = conn.execute("SELECT status, username FROM access_requests").fetchone()
    assert row[0] == "pending"
    assert row[1] == "nickname"

    second = run_once(store, notifier, now=at(days=31, seconds=70))
    assert second.sent == 1
    assert len(notifier.calls) == 2
    assert notifier.calls[0].event_id == notifier.calls[1].event_id


def test_retry_does_not_extend_expiry(store, tmp_path):
    issued = publish_expired(store, tmp_path)
    store.request_access(issued.link_id, "nickname", now=at(days=31))
    before = store.status(issued.bundle_id, now=at(days=31)).links[0]

    notifier = RecordingNotifier(["transient", "transient"])
    run_once(store, notifier, now=at(days=31, seconds=5))
    run_once(store, notifier, now=at(days=31, seconds=70))

    after = store.status(issued.bundle_id, now=at(days=31)).links[0]
    assert after.active_until == before.active_until
    assert after.retention_until == before.retention_until


def test_attempts_stop_when_form_window_closes(store, tmp_path):
    issued = publish_expired(store, tmp_path)
    store.request_access(issued.link_id, "nickname", now=at(days=31))
    notifier = RecordingNotifier()

    # At exactly retention (day 60) the form is closed: drop without sending.
    report = run_once(store, notifier, now=at(days=60))

    assert report.dropped == 1
    assert notifier.calls == []
    assert store.pending_notifications(now=at(days=60)) == []


def test_repeated_presses_merge_into_one_notification(store, tmp_path):
    issued = publish_expired(store, tmp_path)
    store.request_access(issued.link_id, "nickname", now=at(days=31))
    store.request_access(issued.link_id, "@NickName", now=at(days=32))
    store.request_access(issued.link_id, "nickname", now=at(days=33))

    notifier = RecordingNotifier()
    run_once(store, notifier, now=at(days=33))
    assert len(notifier.calls) == 1


def test_rate_limit_by_client_and_publication(tmp_path):
    store = Store(
        tmp_path / "share.sqlite3",
        tmp_path / "storage",
        request_limit_per_client=2,
        request_limit_per_bundle=3,
        request_window_seconds=600,
    )
    issued = store.publish(make_folder(tmp_path / "site", {"index.html": b"x"}), "S", now=BASE)

    store.request_access(issued.link_id, "nick_one", now=at(days=31), client="1.1.1.1")
    store.request_access(issued.link_id, "nick_two", now=at(days=31), client="1.1.1.1")
    with pytest.raises(RateLimited):
        store.request_access(issued.link_id, "nick_three", now=at(days=31), client="1.1.1.1")

    # Per-publication limit across different clients.
    store.request_access(issued.link_id, "nick_three", now=at(days=31), client="2.2.2.2")
    with pytest.raises(RateLimited):
        store.request_access(issued.link_id, "nick_four", now=at(days=31), client="3.3.3.3")


def test_run_once_purges_and_beats(store, tmp_path):
    issued = publish_expired(store, tmp_path, now_expired=at(days=31))
    bundle_dir = store.storage_dir / "bundles" / issued.bundle_id

    report = run_once(store, RecordingNotifier(), now=at(days=60))

    assert report.purged == 1
    assert not bundle_dir.exists()
    assert store.heartbeat_age("worker", now=at(days=60)) == pytest.approx(0)


def test_run_once_cleans_replaced_content_directory(store, tmp_path):
    issued = store.publish(
        make_folder(tmp_path / "site", {"index.html": b"v1"}), "Site", now=BASE
    )
    new_dir = "content-new"
    (store.storage_dir / "bundles" / new_dir).mkdir()
    (store.storage_dir / "bundles" / new_dir / "index.html").write_bytes(b"v2")
    store.switch_content(
        issued.bundle_id,
        content_dir=new_dir,
        main_file="index.html",
        expected_dir=issued.bundle_id,
        now=at(days=1),
    )

    report = run_once(store, RecordingNotifier(), now=at(days=1))

    assert report.content_cleaned == 1
    assert not (store.storage_dir / "bundles" / issued.bundle_id).exists()
    assert (store.storage_dir / "bundles" / new_dir / "index.html").read_bytes() == b"v2"


def test_run_once_purges_expired_uploads(store, tmp_path):
    import asyncio

    from share.uploads import Uploads

    uploads = Uploads(store, ttl_seconds=60)

    async def chunks():
        yield b"not an archive"

    with pytest.raises(Exception):
        asyncio.run(uploads.receive("t", chunks(), now=at(seconds=-120)))

    # A stale row is left behind as if the process died before cleanup.
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            "INSERT INTO mcp_uploads(id, token_id, state, size_bytes, archive_path,"
            " bundle_id, created_ts, expires_ts) VALUES('u1','t','uploaded',1,?,?,?,?)",
            (
                str(uploads.uploads_dir / "u1.tar.gz"),
                "b1",
                at(seconds=-120).timestamp(),
                at(seconds=-1).timestamp(),
            ),
        )
        conn.commit()
    (uploads.uploads_dir / "u1.tar.gz").write_bytes(b"x")

    report = run_once(store, RecordingNotifier(), now=at(seconds=60), uploads=uploads)
    assert report.uploads_purged == 1
    assert not (uploads.uploads_dir / "u1.tar.gz").exists()


def test_build_notifier_requires_url():
    from share.worker import UnconfiguredNotifier, WebhookNotifier, build_notifier

    assert isinstance(build_notifier(environ={}), UnconfiguredNotifier)
    notifier = build_notifier(environ={"SHARE_NOTIFIER_URL": "https://notifier.example/x"})
    assert isinstance(notifier, WebhookNotifier)
    assert notifier.url == "https://notifier.example/x"


def test_webhook_notifier_posts_idempotency_key(store, tmp_path):
    from share.jobs import Notification
    from share.worker import WebhookNotifier

    captured = {}

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout):
        captured["request"] = request
        return FakeResponse()

    notifier = WebhookNotifier("https://notifier.example/x", token="tok")
    import share.jobs as jobs

    original = jobs.urllib.request.urlopen
    jobs.urllib.request.urlopen = fake_urlopen
    try:
        n = Notification(
            event_id="evt-1",
            request_id="r1",
            bundle_id="b1",
            link_id="l1",
            title="T",
            username="nickname",
            requested_at=at(days=31),
        )
        assert notifier.send(n) is True
    finally:
        jobs.urllib.request.urlopen = original

    request = captured["request"]
    assert request.get_header("Idempotency-key") == "evt-1"
    assert request.get_header("Authorization") == "Bearer tok"
    assert b'"tg_username": "nickname"' in request.data



def test_run_once_purges_old_events_and_keeps_the_last_use(store):
    from share import audit
    from share.tokens import TokenStore

    tokens = TokenStore(store.db_path)
    record, raw = tokens.issue("MacBook", ["list"], now=at())
    tokens.authenticate(raw, now=at(days=1))
    actor = audit.Actor(record.id, "MacBook", "mcp")
    audit.log(store.db_path, operation="catalog.list", actor=actor, now=at(days=1))
    audit.log(store.db_path, operation="catalog.list", actor=actor, now=at(days=200))

    report = run_once(store, RecordingNotifier(), now=at(days=201))

    # issue and the first read are past 90 days; the newest read stays.
    assert report.events_purged == 2
    remaining = audit.history(store.db_path, limit=10)["events"]
    assert [(event["operation"], event["at"]) for event in remaining] == [
        ("catalog.list", at(days=200).isoformat())
    ]
    assert tokens.list()[0].last_used_at == at(days=1)


def test_slow_notifier_leaves_work_for_next_cycle(store,tmp_path,monkeypatch):
    from share import jobs
    issued = publish_expired(store,tmp_path)
    for user in ["first_user","second_user"]:
        store.request_access(issued.link_id,user,now=at(days=31))
    clock = iter([0,1,16])
    monkeypatch.setattr(jobs,"time",type("Clock",(),{"monotonic":lambda:next(clock)}))
    assert run_once(store,RecordingNotifier(),now=at(days=31)).sent==1
    assert len(store.pending_notifications(now=at(days=31)))==1
