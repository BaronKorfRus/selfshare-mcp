from urllib.parse import urlsplit

import pytest
import test_video_store
from test_uploads import BASE, at, folder_tar, make_uploads, receive
from test_video_store import meta

from share.embeds import external_url
from share.store import ValidationError
from share.video_stats import stats
from share.web import create_app

videos = test_video_store.videos
SITE = b'<html><head></head><body><iframe src="./_embed/demo"></iframe></body></html>'


@pytest.mark.parametrize(("raw", "player"), [
    ("https://youtu.be/abcd1234ABC?t=10", "https://www.youtube-nocookie.com/embed/abcd1234ABC"),
    ("https://youtube.com/watch?v=abcd1234ABC", "https://www.youtube-nocookie.com/embed/abcd1234ABC"),
    ("https://vkvideo.ru/video-23_47", "https://vkvideo.ru/video_ext.php?oid=-23&id=47"),
    ("https://vk.com/video_ext.php?oid=-23&id=47&hash=abc&autoplay=1", "https://vk.com/video_ext.php?oid=-23&id=47&hash=abc"),
    ("https://rutube.ru/video/" + "a"*32, "https://rutube.ru/play/embed/" + "a"*32),
    ("https://kinescope.io/abc123", "https://kinescope.io/embed/abc123"),
])
def test_external(raw, player):
    assert external_url(raw) == player


@pytest.mark.parametrize("value", ["https://vk.com.evil.example/video1_2", "http://kinescope.io/abc123",
                                   "https://vk.com@evil.example/video1_2", "https://kinescope.io/embed/abc/123",
                                   "javascript:alert(1)", "<iframe>", "https://youtu.be/a"])
def test_disallowed(value):
    with pytest.raises(ValidationError):
        external_url(value)


def test_landing_access(videos, monkeypatch):
    monkeypatch.setenv("SHARE_VIDEO_PUBLIC", "1")
    clock = [BASE]
    videos.clock = lambda: clock[0].timestamp()
    store = videos.store
    uploads = make_uploads(store)
    app = create_app(store, now_fn=lambda: clock[0], base_url="https://test")
    client = app.test_client()
    job = videos.reserve("demo", "web", meta())
    videos.reconcile(job["job_id"])
    video = job["video_id"]
    standalone = urlsplit(job["url"]).path
    assert standalone.endswith("/")
    for path in [standalone, standalone[:-1]+".mp4"]:
        assert b"og:image" in client.get(path).data
    first = receive(uploads, "u", folder_tar({"index.html": SITE}))
    issued = uploads.publish("u", first, "Example")
    page = f"https://test/s/{issued.key}/"
    player = page + "_embed/demo"
    assert client.get(player).status_code == 404
    assert "allow-scripts" not in client.get(page).headers["Content-Security-Policy"]
    upload = receive(uploads, "u", folder_tar({"index.html": SITE, "_embed/demo": ("share:"+video).encode()}))
    with pytest.raises(ValidationError):
        uploads.update("u", upload, issued.bundle_id)
    with store._connect() as db:
        db.execute("INSERT INTO landing_grants VALUES(?,?,?)", (issued.bundle_id,video,at(seconds=60).timestamp()))
    uploads.update("u", upload, issued.bundle_id)
    assert videos.catalog(owner=True)["videos"][0]["landings"] == ["Example"]
    html = client.get(page)
    policy = html.headers["Content-Security-Policy"]
    assert "script-src 'none'" in policy and "frame-src 'self'" in policy
    assert video not in html.text and standalone not in html.text
    videos.manage("revoke", job["link_id"])
    assert "og:image" not in client.get(standalone).text
    response = client.get(player)
    assert response.status_code == 200 and 'class="embedded"' in response.text
    assert "selfshare-about" not in response.text
    assert "frame-ancestors 'self'" in response.headers["Content-Security-Policy"]
    def post(**fields):
        return client.post(player, json=fields, headers={"Origin":"https://test"})
    result = post(action="open").json
    assert result["embed_id"] == "video123"
    assert post(action="heart", session=result["session"], liked=True).json["hearts"] == 1
    assert sum(r["entries"] for r in stats(store, video, 7, now=BASE.timestamp())["daily"]) == 1
    assert client.get(page + "_embed/other").status_code == 404
    clock[0] = at(days=31)
    assert client.get(player).status_code == 404 and post(action="open").status_code == 404
    clock[0] = BASE
    store.revoke(issued.link_id, now=BASE)
    assert client.get(player).status_code == 404 and post(action="poll").status_code == 404


def test_replacement(videos, monkeypatch):
    monkeypatch.delenv("SHARE_VIDEO_PUBLIC", raising=False)
    store = videos.store
    uploads = make_uploads(store)
    app = create_app(store, now_fn=lambda: BASE, base_url="https://test")
    client = app.test_client()
    upload = receive(uploads, "u", folder_tar({"index.html": SITE, "_embed/demo": b"https://youtu.be/abcd1234ABC"}))
    issued = uploads.publish("u", upload, "External")
    player = f"/s/{issued.key}/_embed/demo"
    response = client.get(player)
    assert "https://www.youtube-nocookie.com/embed/abcd1234ABC" in response.text
    assert issued.key not in response.text and response.headers["Referrer-Policy"] == "origin"
    new = receive(uploads, "u", folder_tar({"index.html": b"<h1>Done</h1>"}))
    uploads.update("u", new, issued.bundle_id)
    assert client.get(player).status_code == 404
