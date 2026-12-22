import pytest
import test_owner_http
from cryptography.fernet import Fernet
from starlette.testclient import TestClient
from test_mcp_http import make_settings
from test_owner_http import login
from test_video_store import Provider, meta

from share.mcp_http import create_app

env = test_owner_http.env


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    from share import video_provider

    monkeypatch.setenv("SHARE_VIDEO_ENABLED", "1")
    monkeypatch.setenv("SHARE_VIDEO_BROWSER", "1")
    monkeypatch.setattr(video_provider, "init_upload", Provider().init_upload)


def test_owner_csrf_browser_without_agent(env):
    client, _, _, secret = env
    login(client, secret)
    data = dict(action="begin", **meta())
    assert (
        client.post(
            "/api/video", json=data, headers={"Origin": "https://bad.test"}
        ).status_code
        == 403
    )
    job = client.post("/api/video", json=data).json()
    assert job["state"] == "uploading"
    assert (
        client.post("/api/video", json={"action": "ticket", "job_id": job["job_id"]})
        .json()["upload_url"]
        .startswith("https://")
    )
    assert (
        client.post("/api/video", json={"action": "list"}).json()["videos"][0]["links"][
            0
        ]["url"]
        == job["url"]
    )


def test_scope_denied_and_upload_id_bound_to_device(tmp_path):
    key = tmp_path / "vault"
    key.write_bytes(Fernet.generate_key())
    settings = make_settings(tmp_path, link_vault_key_file=key)

    def headers(scope):
        return {
            "authorization": "Bearer "
            + settings.open_tokens().issue("demo", [scope])[1]
        }

    with TestClient(create_app(settings), client=("127.0.0.1", 123)) as client:
        body = dict(action="begin", **meta())

        def send(h, data):
            return client.post("/v1/video", json=data, headers=h)

        assert send(headers("publish"), body).status_code == 403
        a, b = headers("video_publish"), headers("video_publish")
        assert client.post("/v1/video", headers=a, content=b"video").status_code == 415
        assert send(a, dict(body, title="x" * 20000)).status_code == 413
        job = send(a, body).json()
        query = {"action": "ticket", "job_id": job["job_id"], "sha256": "a" * 64}
        assert send(b, query).status_code == 400
        assert send(a, query).status_code == 200
        assert send(a, dict(query, sha256="b" * 64)).status_code == 400
        assert send(a, {"action": "list"}).status_code == 400


def test_mcp_video_tools(tmp_path):
    from test_mcp_http import Live, call_tool, issue, payload

    key = tmp_path / "vault"
    key.write_bytes(Fernet.generate_key())
    live = Live(create_app(make_settings(tmp_path, link_vault_key_file=key)))
    try:
        regular = issue(live)
        publisher = issue(live, scopes=["video_publish"])
        data = meta()
        data.pop("mime")
        assert call_tool(live, regular, "video_upload_init", data).is_error
        job = payload(call_tool(live, publisher, "video_upload_init", data))
        assert "upload_url" not in job and "url" in job
        assert "url" not in payload(
            call_tool(live, publisher, "video_upload_init", data)
        )
        for _ in range(2):
            result = payload(
                call_tool(live, publisher, "video_publish", {"job_id": job["job_id"]})
            )
            assert result["state"] == "processing" and "url" not in result
        from share.video_store import Videos
        from test_video_notes import BODY, REV

        Videos(live.app.state.share_mcp["store"], "https://test", Provider()).reconcile(job["job_id"])
        fields = {"job_id": job["job_id"], "chunk": BODY, "revision": REV}
        assert call_tool(live, regular, "video_notes", fields).is_error
        assert payload(call_tool(live, publisher, "video_notes", fields))["saved"]
        assert (
            payload(call_tool(live, regular, "video_list", {"include_links": True}))[
                "code"
            ]
            == "forbidden"
        )
    finally:
        live.stop()


def test_owner_delete_rejects_stale_ui(env):
    client, _, _, secret = env
    login(client, secret)
    job = client.post("/api/video", json=dict(action="begin", **meta())).json()
    body = {"action": "delete", "video_id": job["video_id"], "confirm": True}
    for payload in [
        body,
        dict(body, keep_kinescope=0),
        dict(body, keep_kinescope="false"),
    ]:
        assert client.post("/api/video", json=payload).status_code == 400
    assert (
        client.post("/api/video", json=dict(body, keep_kinescope=True)).status_code
        == 200
    )


def test_owner_cloud_failure_and_confirmation(env, monkeypatch):
    from share import video_provider
    from share.video_store import Videos

    client, settings, _, secret = env
    login(client, secret)
    job = client.post("/api/video", json=dict(action="begin", **meta())).json()
    Videos(settings.open_store(), "https://test", Provider()).tick()
    body = {
        "action": "delete",
        "video_id": job["video_id"],
        "confirm": True,
        "keep_kinescope": False,
    }
    calls = []

    def remove(job_id, provider_id):
        calls.append((job_id, provider_id))
        if len(calls) == 1:
            raise video_provider.ProviderError()

    monkeypatch.setattr(video_provider, "delete_video", remove)
    response = client.post("/api/video", json=body)
    assert response.status_code == 502
    assert "Kinescope" in response.json()["error"]
    assert client.post("/api/video", json=body).status_code == 200
    assert calls == [(job["job_id"], job["job_id"])] * 2


def test_private_player_no_public_links_or_metrics(env, monkeypatch):
    from share import video_api
    from share.store import ValidationError
    from share.video_store import Videos

    client, settings, _, secret = env
    store = settings.open_store()
    videos = Videos(store, "https://test", Provider())
    job = videos.reserve("a", "mcp", meta())
    body = {"action": "watch", "video_id": job["video_id"]}
    login(client, secret)
    monkeypatch.setenv("SHARE_VIDEO_BROWSER", "0")
    assert (
        "frame-src https://kinescope.io"
        in client.get("/").headers["content-security-policy"]
    )
    assert client.post("/api/video", json=body).status_code == 400
    videos.tick()
    videos.manage("revoke", job["link_id"])
    with pytest.raises(ValidationError):
        video_api.execute(store, "https://test", "a", body)
    assert client.post("/api/video", json=body).json() == {"embed_id": "video123"}
    with store._connect() as db:
        for table in ["video_sessions", "video_metrics", "video_hearts"]:
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    videos.manage("delete", job["video_id"], True, keep_kinescope=True)
    assert client.post("/api/video", json=body).status_code == 400
