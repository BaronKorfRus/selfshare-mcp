import uuid
from datetime import datetime

import pytest
from cryptography.fernet import Fernet

from share.link_vault import LinkVault
from share.store import Store, ValidationError
from share.video_store import MSK, Videos, expiry


class Provider:
    calls = 0

    def init_upload(self, job, title, size):
        self.calls += 1
        return {
            "provider_id": job,
            "upload_url": "https://uploader.kinescope.io/private",
        }

    def get_status(self, job):
        return {
            "provider_id": job,
            "state": "ready",
            "duration": 100,
            "embed_id": "video123",
            "versions_size": 50,
        }


@pytest.fixture
def videos(tmp_path):
    store = Store(
        tmp_path / "db", tmp_path / "files", vault=LinkVault(Fernet.generate_key())
    )
    return Videos(store, "https://test", Provider())


def meta():
    return {
        "request_id": str(uuid.uuid4()),
        "size": 1000,
        "title": "Test",
        "mime": "video/mp4",
    }


def test_video_calendar_expiry():
    for year, day in [(2026, 28), (2027, 29)]:
        ts = datetime(year, 8, 31, 23, 10, tzinfo=MSK).timestamp()
        assert datetime.fromtimestamp(expiry(ts), MSK) == datetime(
            year + 1, 2, day, 23, 10, tzinfo=MSK
        )


def test_two_clients_same_request(videos):
    from concurrent.futures import ThreadPoolExecutor

    data = meta()
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: videos.reserve("a", "mcp", data), range(2))
    assert a["job_id"] == b["job_id"]
    assert videos.provider.calls == 1
    with pytest.raises(ValidationError):
        videos.reserve("a", "mcp", dict(data, size=200))
    with pytest.raises(ValidationError):
        videos.job("b", a["job_id"], "ticket")


def test_lost_init_response(videos):
    def fail(*args):
        raise TimeoutError

    videos.provider.init_upload = fail
    data = meta()
    assert videos.reserve("a", "mcp", data)["state"] == "review"
    videos.provider.init_upload = None
    assert videos.reserve("a", "mcp", data)["state"] == "review"


def test_revoke_before_ready(videos):
    job = videos.reserve("a", "web", meta())
    videos.manage("revoke", job["link_id"])
    videos.reconcile(job["job_id"])
    first = videos.catalog(True)["videos"][0]
    assert first["links"][0]["status"] == "revoked"
    videos.manage("reissue", job["video_id"])
    assert len(videos.catalog(True)["videos"][0]["links"]) == 2
    assert "url" not in videos.catalog(False)["videos"][0]["links"][0]


def test_no_video_autodelete(videos):
    data = meta()
    job = videos.reserve("a", "web", data)
    videos.tick()
    assert videos.catalog()["usage"]["count"] == 1
    videos.manage("reissue", job["video_id"])
    with pytest.raises(ValidationError):
        videos.manage("delete", job["video_id"])
    videos.manage("delete", job["video_id"], True, keep_kinescope=True)
    result = videos.catalog(True)
    assert result["videos"] == []
    assert result["usage"]["size"] == data["size"]
    with videos.store._connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM video_links WHERE revoked IS NOT NULL AND ciphertext IS NULL"
            ).fetchone()[0]
            == 2
        )
    assert "url" not in videos.reserve("a", "web", data)


def test_view_only_by_default(videos):
    for source in ["macshot", "web", "mcp"]:
        data = meta()
        if source == "macshot":
            data.update(key="abcdefghijklmn" * 4, sha256="a" * 64)
        with pytest.raises(ValidationError):
            videos.reserve("agent", source, dict(data, allow_download=True))
        job = videos.reserve("agent", source, data)
        videos.reconcile(job["job_id"])
        videos.manage("reissue", job["video_id"])
        assert "url" not in videos.job("agent", job["job_id"], "status")
    with videos.store._connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM video_links WHERE allow_download=0"
            ).fetchone()[0]
            == 6
        )


def test_review_does_not_block_cancel(videos):
    from share.video_api import alerts

    job = videos.reserve("agent", "web", meta())
    videos.clock = lambda: 1e10
    videos.tick()
    assert alerts(videos.store) == 1
    assert "url" not in videos.catalog(True)["videos"][0]["links"][0]
    assert videos.job("agent", job["job_id"], "cancel")["state"] == "cancelled"
    assert alerts(videos.store) == 0


def test_default_delete_and_retry(videos):
    from share.video_provider import ProviderError
    from share.video_store import VideoRemovalError

    job = videos.reserve("a", "web", meta())
    target = job["video_id"]
    with pytest.raises(ValidationError):
        videos.manage("delete", target, True)
    videos.tick()
    calls = []

    def remove(job_id, provider_id):
        calls.append((job_id, provider_id))
        with pytest.raises(ValidationError):
            videos.manage("delete", target, True, keep_kinescope=True)
        with pytest.raises(ValidationError):
            videos.manage("reissue", target)
        if len(calls) == 1:
            raise ProviderError()

    videos.provider.delete_video = remove
    before = videos.catalog(True)
    with pytest.raises(VideoRemovalError):
        videos.manage("delete", target, True)
    assert videos.catalog(True) == before
    videos.manage("delete", target, True)
    assert calls == [(job["job_id"], job["job_id"])] * 2
    assert videos.catalog()["videos"] == []
    assert videos.catalog()["usage"]["count"] == 0
