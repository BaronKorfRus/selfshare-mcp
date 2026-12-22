import json
from urllib.parse import urlsplit

import pytest
from test_video_store import videos, meta
from test_video_web import page

from share.store import ValidationError
from share.video_notes import validate

NOTES = dict(title="Показ", topic="Видео", description="Демонстрация плеера", main_point="Главное",
             summary=[dict(start=0, heading="Начало", text="Введение")],
             transcript=[dict(start=0, text="Проверка"), dict(start=10, text="Второй абзац")])
BODY = json.dumps(NOTES, ensure_ascii=False)
REV = "a"*32


def test_atomic_visible_only_to_active_viewers(videos, page):
    _, job, app, post = page
    job_id = job["job_id"]
    vid = job["video_id"]
    data = dict(chunk=BODY, revision=REV)
    with pytest.raises(ValidationError):
        videos.annotate("a", job_id, data)
    videos.reconcile(job_id)
    with pytest.raises(ValidationError):
        videos.annotate("b", job_id, data)
    client = app.test_client()
    path = urlsplit(job["url"]).path
    first = videos.annotate("a", job_id, dict(data, chunk=BODY[:20], final=False))
    assert not first["saved"]
    assert "notes" not in post(client, "open", notes_revision="").json
    final = dict(data, part=1, chunk=BODY[20:])
    for _ in range(2):
        assert videos.annotate("a", job_id, final)["saved"]
    info = post(client, "open", notes_revision="").json
    assert info["notes"] == NOTES and info["notes_revision"] == REV
    assert "notes" not in post(client, "poll", session=info["session"], notes_revision=REV).json
    preview = client.get(path, base_url="https://test", headers={"User-Agent":"TelegramBot"}).text
    assert NOTES["description"] in preview and "Второй абзац" not in preview
    assert "Второй абзац" not in str(videos.catalog(False, True))
    videos.remove_notes(vid, REV)
    assert post(client, "open", notes_revision=REV).json["notes"] is None
    with pytest.raises(ValidationError):
        videos.annotate("a", job_id, data)
    previous = videos.catalog(False, True)["videos"][0]["notes_revision"]
    videos.annotate("b", job_id, dict(data, previous=previous, revision="b"*32), update=True)
    videos.manage("revoke", job["link_id"])
    assert post(client, "open", notes_revision="").json == {"state":"closed"}
    with pytest.raises(ValidationError):
        videos.annotate("a", job_id, dict(data, previous="b"*32))
    videos.manage("delete", vid, True, keep_kinescope=True)
    with videos.store._connect() as db:
        assert not db.execute("SELECT * FROM video_notes").fetchall()


@pytest.mark.parametrize("change", [
    {"title": "a"*81}, {"description": "https://example.org"},
    {"summary": []}, {"transcript": [{"start":100,"text":"Предел"}]},
    {"transcript": [{"start":True,"text":"Время"}]}, {"topic":None},
    {"transcript": [{"start":1,"text":"A"},{"start":1,"text":"Б"}]},
])
def test_invalid_notes(change):
    with pytest.raises(ValidationError):
        validate(json.dumps(dict(NOTES, **change)), 100)
