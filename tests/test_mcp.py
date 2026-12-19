import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]


def make_folder(root, files):
    root.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def _payload(result) -> dict:
    if result.structured_content:
        data = result.structured_content
        if set(data) == {"result"}:
            return data["result"]
        return data
    return json.loads(result.content[0].text)


def _text(result) -> str:
    return " ".join(getattr(item, "text", "") for item in result.content)


def run_stdio(data_dir: Path, scenario) -> None:
    env = os.environ.copy()
    env.update(
        {
            "SHARE_MCP_TRANSPORT": "local",
            "SHARE_DATA_DIR": str(data_dir),
            "SHARE_DB_PATH": str(data_dir / "share.sqlite3"),
            "SHARE_STORAGE_DIR": str(data_dir / "storage"),
            "SHARE_PUBLIC_BASE_URL": "https://share.example",
        }
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "share.mcp_server"],
        env=env,
        cwd=str(ROOT),
    )

    async def main():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await scenario(session)

    asyncio.run(main())


def test_mcp_discovers_tools(tmp_path):
    async def scenario(session):
        tools = (await session.list_tools()).tools
        names = {tool.name for tool in tools}
        assert {"publish", "status", "revoke", "reissue"} <= names
        publish = next(tool for tool in tools if tool.name == "publish")
        assert "source" in publish.input_schema.get("properties", {})
        assert "title" in publish.input_schema.get("properties", {})

    run_stdio(tmp_path, scenario)


def test_mcp_publish_status_reissue_revoke(tmp_path):
    src = make_folder(tmp_path / "site", {"index.html": b"<h1>hi</h1>"})

    async def scenario(session):
        published = await session.call_tool("publish", {"source": str(src), "title": "Пример"})
        assert published.is_error is False
        data = _payload(published)
        assert data["ok"] is True
        assert data["url"].startswith("https://share.example/s/")
        assert data["active_until"] and data["retention_until"]
        bundle = data["id"]

        status = _payload(await session.call_tool("status", {"id": bundle}))
        assert status["id"] == bundle
        assert status["links"][0]["state"] == "active"

        reissued = _payload(await session.call_tool("reissue", {"id": bundle}))
        assert reissued["id"] == bundle
        assert reissued["url"] != data["url"]

        revoked = _payload(await session.call_tool("revoke", {"id": bundle}))
        assert revoked["revoked"] >= 1

        after = _payload(await session.call_tool("status", {"id": bundle}))
        assert all(link["state"] == "closed" for link in after["links"])

    run_stdio(tmp_path, scenario)


def test_mcp_failed_publish_has_no_link(tmp_path):
    async def scenario(session):
        result = await session.call_tool(
            "publish", {"source": str(tmp_path / "missing"), "title": "T"}
        )
        assert result.is_error is True
        assert "/s/" not in _text(result)
        assert "url" not in _text(result)

    run_stdio(tmp_path, scenario)


def test_mcp_unknown_status_is_error(tmp_path):
    async def scenario(session):
        result = await session.call_tool("status", {"id": "nope"})
        assert result.is_error is True

    run_stdio(tmp_path, scenario)


# --- upload / ingest (the private channel payload) --------------------------


def _ingest_env(data_dir: Path) -> dict:
    env = os.environ.copy()
    env.update(
        {
            "SHARE_DATA_DIR": str(data_dir),
            "SHARE_DB_PATH": str(data_dir / "share.sqlite3"),
            "SHARE_STORAGE_DIR": str(data_dir / "storage"),
            "SHARE_PUBLIC_BASE_URL": "https://share.example",
        }
    )
    return env


def test_upload_frame_is_published_by_ingest(tmp_path):
    import subprocess

    from share.store import Store
    from share.upload import build_payload

    src = make_folder(
        tmp_path / "site",
        {"index.html": b"<h1>upload</h1>", "assets/app.css": b"body{}"},
    )
    payload = build_payload(src, "Upload")
    proc = subprocess.run(
        [sys.executable, "-m", "share.ingest"],
        input=payload,
        capture_output=True,
        cwd=str(ROOT),
        env=_ingest_env(tmp_path),
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert "/s/" in data["url"]

    store = Store(tmp_path / "share.sqlite3", tmp_path / "storage")
    key = data["url"].split("/s/")[1].rstrip("/")
    assert store.resolve(key).state == "active"
    assert (tmp_path / "storage" / "bundles" / data["id"] / "assets" / "app.css").is_file()
    # ingest staging is cleaned up
    assert not any((tmp_path / "storage" / ".staging").iterdir())


def test_ingest_rejects_traversal_archive(tmp_path):
    import io
    import subprocess
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        evil = tarfile.TarInfo("../escape.txt")
        evil.size = 4
        tar.addfile(evil, io.BytesIO(b"evil"))
    header = json.dumps({"title": "x", "name": "site"}).encode()
    payload = header + b"\n" + buffer.getvalue()

    proc = subprocess.run(
        [sys.executable, "-m", "share.ingest"],
        input=payload,
        capture_output=True,
        cwd=str(ROOT),
        env=_ingest_env(tmp_path),
        timeout=60,
    )
    assert proc.returncode == 1
    assert b"/s/" not in proc.stdout


def test_build_payload_rejects_missing_source(tmp_path):
    from share.store import ValidationError
    from share.upload import build_payload

    with pytest.raises(ValidationError):
        build_payload(tmp_path / "missing", "t")



# --- events for the private channel and the local transport -----------------


def test_ingest_success_is_recorded_as_ssh(tmp_path):
    import subprocess

    from share import audit
    from share.upload import build_payload

    src = make_folder(tmp_path / "site", {"index.html": b"<h1>ssh</h1>"})
    proc = subprocess.run(
        [sys.executable, "-m", "share.ingest"],
        input=build_payload(src, "Ssh"),
        capture_output=True,
        cwd=str(ROOT),
        env=_ingest_env(tmp_path),
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")

    [event] = audit.history(tmp_path / "share.sqlite3", limit=10)["events"]
    assert (event["operation"], event["result"], event["source"]) == (
        "publication.publish",
        "ok",
        "ssh",
    )


def test_ingest_failure_is_recorded_once_without_paths(tmp_path):
    import io
    import subprocess
    import tarfile

    from share import audit

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        evil = tarfile.TarInfo("../escape.txt")
        evil.size = 4
        tar.addfile(evil, io.BytesIO(b"evil"))
    payload = json.dumps({"title": "x", "name": "site"}).encode() + b"\n" + buffer.getvalue()

    proc = subprocess.run(
        [sys.executable, "-m", "share.ingest"],
        input=payload,
        capture_output=True,
        cwd=str(ROOT),
        env=_ingest_env(tmp_path),
        timeout=60,
    )
    assert proc.returncode == 1

    [event] = audit.history(tmp_path / "share.sqlite3", limit=10)["events"]
    assert (event["operation"], event["result"], event["source"]) == (
        "publication.publish",
        "failed",
        "ssh",
    )
    assert event["reason"] == "invalid_input"
    assert "escape" not in json.dumps(event)


def test_local_transport_failure_is_recorded_once(tmp_path, monkeypatch):
    from share import audit
    from share.mcp_server import LocalTransport

    monkeypatch.setenv("SHARE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHARE_DB_PATH", str(tmp_path / "share.sqlite3"))
    monkeypatch.setenv("SHARE_STORAGE_DIR", str(tmp_path / "storage"))

    result = LocalTransport().publish(str(tmp_path / "missing"), "T")
    assert result["ok"] is False

    [event] = audit.history(tmp_path / "share.sqlite3", limit=10)["events"]
    assert (event["operation"], event["result"], event["source"]) == (
        "publication.publish",
        "failed",
        "local",
    )


def test_ssh_actor_label_is_only_a_validated_account(monkeypatch):
    from share.mcp_server import SshTransport

    monkeypatch.setenv("USER", "owner.name")
    assert SshTransport._actor_env() == [
        "-e",
        "SHARE_ACTOR_SOURCE=ssh",
        "-e",
        "SHARE_ACTOR_LABEL=owner.name",
    ]

    monkeypatch.setenv("USER", "bad name; rm -rf /")
    assert SshTransport._actor_env() == ["-e", "SHARE_ACTOR_SOURCE=ssh"]

    monkeypatch.setenv("USER", "x" * 33)
    assert SshTransport._actor_env() == ["-e", "SHARE_ACTOR_SOURCE=ssh"]
