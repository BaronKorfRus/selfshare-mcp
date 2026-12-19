import json
import threading
from uuid import uuid4

import pytest

from share import video_provider as vp

PROJECT = str(uuid4())
VIDEO = str(uuid4())
ENDPOINT = f"https://eu-ams-uploader-1.kinescope.io/v2/upload/{uuid4()}"
POLICY = {"privacy_type": "custom", "privacy_domains": ["share.example.org"]}


class Fake:
    def __init__(self):
        self.calls = []
        self.project = dict(POLICY, id=PROJECT, name="SelfShare")
        self.video = dict(
            POLICY,
            id=VIDEO,
            project_id=PROJECT,
            folder_id=None,
            status="done",
            duration=8.5,
            embed_link="https://kinescope.io/embed/abc123",
            assets=[
                {"quality": "original", "file_size": 30},
                {"quality": "360p", "file_size": 15, "download_link": "private"},
            ],
        )

    def delete(self, video):
        self.calls.append(("DELETE", video, None))

    def __call__(self, host, path, body=None):
        self.calls.append((host, path, body))
        if path == f"/v1/projects/{PROJECT}":
            return self.project
        if path == "/v2/init":
            return {"id": VIDEO, "endpoint": ENDPOINT}
        assert path == f"/v1/videos/{VIDEO}"
        return self.video


@pytest.fixture
def broker(tmp_path):
    return vp.Broker(tmp_path / "jobs.db", PROJECT, Fake())


@pytest.mark.parametrize("title", ["Mac", "Web", "MCP"])
def test_project_root(broker, title):
    job = uuid4().hex
    assert broker.init_upload(job, title, 30) == {
        "provider_id": VIDEO,
        "upload_url": ENDPOINT,
    }
    assert broker.request.calls == [
        ("api.kinescope.io", f"/v1/projects/{PROJECT}", None),
        (
            "uploader.kinescope.io",
            "/v2/init",
            {
                "filesize": 30,
                "type": "video",
                "title": title,
                "parent_id": PROJECT,
                "filename": "video.mp4",
            },
        ),
    ]
    assert broker.get_status(job) == {
        "provider_id": VIDEO,
        "state": "ready",
        "duration": 8.5,
        "embed_id": "abc123",
        "versions_size": 15,
    }
    assert ENDPOINT.encode() not in broker.path.read_bytes()


@pytest.mark.parametrize(
    "fields",
    [
        {"project_id": str(uuid4())},
        {"folder_id": str(uuid4())},
        {"id": str(uuid4())},
        {"privacy_domains": ["*"]},
        {"privacy_type": "anywhere"},
        {"duration": 0},
        {"embed_link": "https://foreign.invalid/embed/test"},
    ],
)
def test_wrong_parent(broker, fields):
    job = uuid4().hex
    broker.init_upload(job, "test", 30)
    broker.request.video.update(fields)
    assert broker.get_status(job)["state"] == "review"
    with pytest.raises(vp.ProviderError):
        broker.delete_video(job, VIDEO)
    assert all(call[0] != "DELETE" for call in broker.request.calls)


def test_unsafe_project(broker):
    broker.request.project["privacy_domains"] = [
        "share.example.org",
        "elsewhere.invalid",
    ]
    with pytest.raises(vp.ProviderError):
        broker.init_upload(uuid4().hex, "test", 30)
    assert len(broker.request.calls) == 1


def test_lost_init_response(tmp_path):
    fake = Fake()
    job = uuid4().hex

    def lost(*args):
        reply = fake(*args)
        if args[1] == "/v2/init":
            raise TimeoutError("private")
        return reply

    for request in [lost, fake]:
        broker = vp.Broker(tmp_path / "jobs.db", PROJECT, request)
        with pytest.raises(vp.ProviderError) as error:
            broker.init_upload(job, "test", 30)
        assert "private" not in str(error.value)
    assert sum(path == "/v2/init" for _, path, _ in fake.calls) == 1


def test_socket(broker, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = vp.Path("provider.sock")
    monkeypatch.setattr(vp, "SOCKET", str(path))
    monkeypatch.setattr(vp, "STATUS_SOCKET", str(path))
    with vp.Server(str(path), broker) as server:
        assert path.stat().st_mode & 0o777 == 0o660
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            job = uuid4().hex
            assert vp.init_upload(job, "test", 30)["upload_url"] == ENDPOINT
            assert vp.get_status(job)["state"] == "ready"
            for payload in [
                {"op": "status", "job_id": uuid4().hex},
                {"op": "status", "job_id": job, "url": "invalid"},
                {"op": "delete", "job_id": job},
            ]:
                with pytest.raises(vp.ProviderError):
                    vp._call(payload)
            vp.delete_video(job, VIDEO)
            assert broker.request.calls[-1] == ("DELETE", VIDEO, None)
        finally:
            server.shutdown()
            thread.join()


def test_forbidden_redirect(monkeypatch):
    class Response:
        status = 307

        def read(self, size):
            pytest.fail("redirect body should not be read")

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.kinescope.io"

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(vp, "HTTPSConnection", Connection)
    with pytest.raises(vp.ProviderError):
        vp.Kinescope(str(uuid4()))("api.kinescope.io", "/v1/projects/" + PROJECT)


def test_ticket_has_no_api_token(monkeypatch, tmp_path):
    token = str(uuid4())
    fake = Fake()
    monkeypatch.setattr(vp.Kinescope, "_fetch", lambda self, *args: fake(*args))
    broker = vp.Broker(tmp_path / "jobs.db", PROJECT, vp.Kinescope(token))
    assert token not in json.dumps(broker.init_upload(uuid4().hex, "test", 30))
    for endpoint in [
        ENDPOINT.replace(".io/", ".io.invalid/"),
        ENDPOINT + "?redirect=x",
        ENDPOINT.rsplit("/", 1)[0] + "/" + token,
    ]:
        monkeypatch.setattr(
            vp.Kinescope,
            "_fetch",
            lambda *args, endpoint=endpoint: {"endpoint": endpoint},
        )
        with pytest.raises(vp.ProviderError):
            broker.request("uploader.kinescope.io", "/v2/init", {})


def test_status_only_socket(broker, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(vp, "STATUS_SOCKET", "status.sock")
    job = uuid4().hex
    broker.init_upload(job, "test", 30)
    with vp.Server("status.sock", broker, status_only=True) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert vp.get_status(job)["state"] == "ready"
            monkeypatch.setattr(vp, "SOCKET", "status.sock")
            with pytest.raises(vp.ProviderError):
                vp.init_upload(uuid4().hex, "new", 30)
            with pytest.raises(vp.ProviderError):
                vp.delete_video(job, VIDEO)
            assert len(broker.request.calls) == 3
        finally:
            server.shutdown()
            thread.join()


def test_restart_rotates_synthetic_credential(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("STATE_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("SHARE_VIDEO_PROJECT_ID", PROJECT)
    monkeypatch.setattr(vp, "SOCKET", "provider.sock")
    monkeypatch.setattr(vp, "STATUS_SOCKET", "status/status.sock")
    monkeypatch.setattr(vp.os, "umask", lambda mode: None)
    fake = Fake()
    job = uuid4().hex
    observed = []

    def fetch(self, *args):
        observed.append(self._token)
        return fake(*args)

    def serve(self):
        if self.status_only:
            return
        if not observed:
            self.broker.init_upload(job, "test", 30)
        else:
            assert self.broker.get_status(job)["state"] == "ready"

    monkeypatch.setattr(vp.Kinescope, "_fetch", fetch)
    monkeypatch.setattr(vp.Server, "serve_forever", serve)
    monkeypatch.setattr(vp.Server, "shutdown", lambda self: None)
    first, second = str(uuid4()), str(uuid4())
    for token in [first, second]:
        (tmp_path / "share-kinescope-write").write_text(token)
        vp.main()
        assert token.encode() not in (tmp_path / "jobs.db").read_bytes()
    assert observed == [first, first, second]


def test_upload_query_bound_to_video(monkeypatch):
    client = vp.Kinescope(str(uuid4()))
    data = {"id": VIDEO, "endpoint": ENDPOINT + "?id=" + VIDEO}
    monkeypatch.setattr(client, "_fetch", lambda *args: data)
    assert client(vp.UPLOADER, "/v2/init", {}) == data
    data["endpoint"] = ENDPOINT + "?id=" + PROJECT
    with pytest.raises(vp.ProviderError):
        client(vp.UPLOADER, "/v2/init", {})


def test_delete_bound_video_once(broker):
    job = uuid4().hex
    broker.init_upload(job, "test", 30)
    for j, v in [(uuid4().hex, VIDEO), (job, str(uuid4()))]:
        with pytest.raises(vp.ProviderError):
            broker.delete_video(j, v)
    assert broker.delete_video(job, VIDEO) == {"deleted": True}
    restarted = vp.Broker(broker.path, PROJECT, broker.request)
    assert restarted.delete_video(job, VIDEO) == {"deleted": True}
    assert [c for c in broker.request.calls if c[0] == "DELETE"] == [
        ("DELETE", VIDEO, None)
    ]


@pytest.mark.parametrize("success", [True, False, 1, None])
def test_delete_requires_positive_receipt(monkeypatch, success):
    class Connection:
        status = 200

        def __init__(self, host, timeout):
            assert host == vp.API

        def request(self, method, path, body, headers):
            assert (method, path, body) == ("DELETE", "/v1/videos/" + VIDEO, None)

        def getresponse(self):
            return self

        def read(self, size):
            return json.dumps({"data": {"success": success}}).encode()

        def close(self):
            pass

    monkeypatch.setattr(vp, "HTTPSConnection", Connection)
    api = vp.Kinescope(str(uuid4()))
    if success is True:
        api.delete(VIDEO)
    else:
        with pytest.raises(vp.ProviderError):
            api.delete(VIDEO)


def test_analytics_bound_filtered_cached(broker):
    job = uuid4().hex
    broker.init_upload(job, "test", 30)
    fake = broker.request
    calls = []

    def request(host, path, body=None):
        if path.startswith("/v1/analytics/overview?"):
            assert host == vp.API and "video_id="+VIDEO in path
            calls.append(path)
            return {"total":dict(views=2,player_loads=4,watch_time=12,unique_views=2),
                    "top":{"devices":[{"name":"mobile","views":2,"extra":"private"}]}}
        return fake(host,path,body)
    broker.request = request
    for _ in range(2):
        result = broker.analytics(job,7)
        assert result["views"] == 2 and "private" not in str(result)
    with pytest.raises(vp.ProviderError):
        broker.analytics(uuid4().hex,7)
    with pytest.raises(vp.ProviderError):
        broker.analytics(job,8)
    assert len(calls)==1


def test_domain_change_does_not_hide_metrics_or_allow_delete(broker):
    job = uuid4().hex
    broker.init_upload(job, "test", 30)
    fake = broker.request
    fake.video["privacy_domains"] = ["other.example"]
    assert broker.get_status(job)["state"] == "review"
    with pytest.raises(vp.ProviderError):
        broker.delete_video(job, VIDEO)

    def request(host, path, body=None):
        if path.startswith("/v1/analytics/overview?"):
            return {"total": dict(views=2, player_loads=4, watch_time=12, unique_views=2)}
        return fake(host, path, body)

    broker.request = request
    assert broker.analytics(job, 7)["views"] == 2
    fake.video["project_id"] = str(uuid4())
    with pytest.raises(vp.ProviderError):
        broker.analytics(job, 14)
