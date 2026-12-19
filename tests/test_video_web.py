from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest
import test_video_store
from test_video_store import meta

from share.video_stats import stats
from share.web import create_app

videos = test_video_store.videos


@pytest.fixture
def page(videos, monkeypatch):
    monkeypatch.setenv("SHARE_VIDEO_PUBLIC", "1")
    clock = [1700000000.0]
    videos.clock = lambda: clock[0]
    job = videos.reserve("a", "web", meta())
    app = create_app(
        videos.store,
        base_url="https://test",
        now_fn=lambda: datetime.fromtimestamp(clock[0], UTC),
    )

    def post(client, action, url=job["url"], **kwargs):
        return client.post(
            urlsplit(url).path,
            base_url="https://test",
            headers={"Origin": "https://test"},
            json=dict(action=action, **kwargs),
        )

    return clock, job, app, post


def test_waiting_is_not_view_and_revoked_player(videos, page):
    _, job, app, post = page
    c = app.test_client()
    assert post(c, "open").json == {"state": "waiting"}
    videos.reconcile(job["job_id"])
    path = urlsplit(job["url"]).path
    response = c.get(path, base_url="https://test")
    assert b'/favicon.ico?v=1' in response.data and b'/about/' in response.data
    assert response.text.count('id="selfshare-about"') == 1
    assert 'aria-label="Скрыть плашку"' in response.text
    assert c.get("/video-ui/project.css").mimetype == "text/css"
    assert "img-src 'self'" in response.headers["Content-Security-Policy"]
    assert c.get("/favicon.ico").status_code == 200
    assert b"video123" not in response.data and path.encode() not in response.data
    data = post(c, "open").json
    assert data["embed_id"] == "video123" and "entries" not in data
    videos.manage("revoke", job["link_id"])
    assert post(c, "poll", session=data["session"]).json == {"state": "closed"}
    assert post(c, "heart", session=data["session"], liked=True).status_code == 403


def test_public_heart_total(videos, page):
    _, job, app, post = page
    videos.reconcile(job["job_id"])
    link = videos.manage("reissue", job["video_id"])["url"]
    a, b = app.test_client(), app.test_client()
    s = post(a, "open").json["session"]
    assert post(b, "heart", session=s, liked=True).status_code == 403
    for _ in range(2):
        assert post(a, "heart", session=s, liked=True).json["hearts"] == 1
    assert post(a, "open", link).json["liked"]
    t = post(b, "open", link).json["session"]
    assert post(b, "heart", link, session=t, liked=True).json["hearts"] == 2
    assert post(a, "heart", session=s, liked=False).json["hearts"] == 1


def test_seek_is_not_completion(videos, page):
    clock, job, app, post = page
    videos.reconcile(job["job_id"])
    a = app.test_client()
    session = post(a, "open").json["session"]
    for i, pos in enumerate([0, 1, 2, 3, 4, 5, 99], 1):
        clock[0] += 1
        for _ in range(2):
            assert (
                post(
                    a,
                    "event",
                    session=session,
                    seq=i,
                    position=pos,
                    playing=True,
                    buffering=False,
                    quality="720p",
                ).status_code
                == 200
            )
    s = stats(videos.store, job["video_id"], 7, now=clock[0])
    assert (s["entries"], s["starts"], s["completions"], s["seconds"]) == (1, 1, 0, 5)


def test_expiry_and_renewal(videos, page):
    clock, job, app, post = page
    videos.reconcile(job["job_id"])
    clock[0] += 366 * 86400
    a = app.test_client()
    assert post(a, "open").json["state"] == "expired"
    assert post(a, "renew", contact="test@example.test").status_code == 200
    assert videos.catalog(False, True)["videos"][0]["requests"]
    videos.tick()
    assert videos.catalog()["videos"][0]["state"] == "ready"


def test_secret_redaction():
    import logging

    from share.web import install_log_redaction

    log = logging.getLogger("video-test")
    install_log_redaction(log)
    record = log.makeRecord(
        "test", 20, "", 1, "GET /v/%s.mp4 HTTP/1.1", ("synthetic",), None
    )
    assert log.filter(record) and "synthetic" not in record.getMessage()


@pytest.mark.parametrize("days", [7, 14, 30])
def test_day_rollover(videos, page, days):
    clock, job, app, post = page
    clock[0] = datetime(2026, 1, 1, 20, 59, 57, tzinfo=UTC).timestamp()
    videos.reconcile(job["job_id"])
    c = app.test_client()
    session = post(c, "open").json["session"]
    for i in range(20):
        assert (
            post(
                c,
                "event",
                session=session,
                seq=i + 1,
                position=5 * i,
                playing=True,
                buffering=False,
            ).status_code
            == 200
        )
        clock[0] += 5
    totals = stats(videos.store, job["video_id"], days, job["link_id"], clock[0])
    assert len(totals["daily"]) == days
    assert totals["daily"][-2]["entries"] == 1
    assert totals["daily"][-1]["starts"] == totals["completions"] == 1


def test_progress_survives_sessions_without_recounting(videos, page):
    clock, job, app, post = page
    videos.reconcile(job["job_id"])
    viewer = app.test_client()

    def watch(client, start, end):
        session = post(client, "open").json["session"]
        for seq, pos in enumerate(range(start, end + 1, 5), 1):
            clock[0] += 5
            assert post(client, "event", session=session, seq=seq, position=pos,
                        playing=True, buffering=False).status_code == 200

    def result():
        return stats(videos.store, job["video_id"], 7, now=clock[0])

    watch(viewer, 0, 50)
    watch(viewer, 0, 50)
    watch(app.test_client(), 50, 100)
    assert result()["completions"] == 0
    assert result()["progress"]["mean"] == 50
    clock[0] += 90000
    videos.tick()
    watch(viewer, 50, 95)
    assert result()["completions"] == 1
    watch(viewer, 0, 100)
    assert result()["completions"] == 1
    assert result()["progress"]["recent"][0]["percent"] == 100
    videos.manage("revoke", job["link_id"])
    assert result()["progress"]["count"] == 0


def test_progress_migrates_existing_intervals_once(videos, page):
    from share.video_stats import migrate_progress
    clock, job, app, post = page
    videos.reconcile(job["job_id"])
    viewer = app.test_client()
    with videos.store._connect() as db:
        db.execute("DELETE FROM meta WHERE key='video_progress_v1'")
    for i in [0, 50]:
        post(viewer, "open")
        with videos.store._connect() as db:
            db.execute("UPDATE video_sessions SET position=?,intervals=? WHERE position IS NULL",
                       (i+45, f"[[{i},{i+45}]]"))
        clock[0] += 1
    with videos.store._connect() as db:
        migrate_progress(db)
        migrate_progress(db)
    progress = stats(videos.store, job["video_id"], 7, now=clock[0])["progress"]
    assert progress["recent"] == [{"percent":90, "position":95}]


def test_video_social_card(videos, page):
    import re
    _, job, app, _ = page
    videos.reconcile(job["job_id"])
    path = urlsplit(job["url"]).path
    client = app.test_client()
    response = client.get(path, headers={"User-Agent": "TelegramBot"})
    assert b"video123" not in response.data and path.encode() not in response.data
    assert 'property="og:title" content="Test"' in response.text
    assert "Видео ·" in response.text and not response.headers.get("Set-Cookie")
    image = re.search('property="og:image" content="https://test([^"]+)"', response.text)[1]
    assert client.get(image).mimetype == "image/jpeg"
    videos.manage("revoke", job["link_id"])
    assert client.get(image).status_code == 404
    assert "og:image" not in client.get(path).text


def test_poster_changes_signed_card_and_owner_preview(videos, page, monkeypatch):
    import re
    from share import thumbnails
    from share.owner_media import video_preview
    from share.social import render

    _, job, app, _ = page
    videos.reconcile(job["job_id"])
    path = urlsplit(job["url"]).path
    client = app.test_client()
    store = videos.store

    def card():
        html = client.get(path, headers={"User-Agent": "TelegramBot"}).text
        return re.search('property="og:image" content="https://test([^"]+)"', html)[1]

    previous = card()
    monkeypatch.setattr(thumbnails, "render", lambda name, data: data)
    for title in ("First", "Second"):
        image = render("Видео", title, "")
        monkeypatch.setattr(thumbnails, "poster", lambda embed, base, image=image: image)
        thumbnails.refresh(store, "https://test", True, {})
        assert card() != previous
        previous = card()
        assert client.get(previous).data == image
        assert video_preview(store, job["video_id"]).body == image
    monkeypatch.setattr(thumbnails, "poster", lambda *a: 1 / 0)
    thumbnails.refresh(store, "https://test", True, {})
    assert card() == previous
    videos.manage("revoke", job["link_id"])
    assert client.get(previous).status_code == 404


@pytest.mark.parametrize("target", ["http://kinescope.io/a", "https://kinescope.io.example/a",
                                    "https://localhost/a", "https://x@kinescope.io/a"])
def test_poster_redirect_is_restricted(target):
    from share.thumbnails import PosterRedirect
    with pytest.raises(ValueError):
        PosterRedirect().redirect_request(None, None, 302, "", {}, target)


def test_short_video_and_legacy_macshot_routes(videos, page):
    _, job, app, _ = page
    assert len(urlsplit(job["url"]).path.split("/")[2]) == 22
    client = app.test_client()
    legacy = "abcdefghijklmno1234567890123" * 2
    data = dict(meta(), key=legacy, sha256="a" * 64)
    old = videos.reserve("mac", "macshot", data)
    videos.reconcile(old["job_id"])
    new = videos.manage("reissue", old["video_id"])
    path = urlsplit(new["url"]).path
    assert len(path.split("/")[2]) == 22
    for url in (path, f"/v/{legacy}/", f"/v/{legacy}.mp4"):
        assert client.get(url).status_code == 200
    assert client.get(path[:-2] + "/").status_code == 404
    videos.manage("revoke", old["link_id"])
    assert 'property="og:image"' not in client.get(f"/v/{legacy}.mp4").text
    assert 'property="og:image"' in client.get(path).text


def test_stale_missing_poster_uses_fallback_without_blocking(videos, page, monkeypatch):
    import re
    from share import social

    clock, job, app, _ = page
    videos.reconcile(job["job_id"])
    clock[0] += 120
    (videos.store.storage_dir / ".previews").mkdir()
    client = app.test_client()
    html = client.get(urlsplit(job["url"]).path).text
    image = re.search('property="og:image" content="https://test([^"]+)"', html)[1]
    monkeypatch.setattr(social.time, "sleep", lambda _: pytest.fail("stale poster must not block a request"))
    assert client.get(image).mimetype == "image/jpeg"
