"""Client upload command, skills over MCP, prompts and mini-apps."""

import asyncio
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
from datetime import timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx2
import pytest

from share import mcp_ui
from share.mcp_resources import _frontmatter, load_catalog
from tests.test_mcp_http import Live, issue, make_settings
from share.mcp_http import create_app

UTC = timezone.utc
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPLOAD_SCRIPT = os.path.join(ROOT, ".agents", "skills", "share-publish", "scripts", "upload.py")


class CaptureServer:
    def __init__(self, status=200, body=None, location=None):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                outer.requests.append(
                    {"headers": dict(self.headers), "body": self.rfile.read(length)}
                )
                payload = body
                if payload is None:
                    payload = json.dumps({"ok": True, "upload_id": "synthetic-id"}).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                if location:
                    self.send_header("location", location)
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/upload"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def run_upload(path, url, token="test-token-value"):
    env = os.environ.copy()
    env["SHARE_MCP_TOKEN"] = token
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, UPLOAD_SCRIPT, str(path), "--url", url],
        capture_output=True,
        env=env,
        timeout=120,
    )


# --- client command ----------------------------------------------------------


def test_check_site_before_upload(tmp_path):
    (tmp_path / "index.html").write_text('<link rel="stylesheet" href="css/site.css">')
    (tmp_path / "css").mkdir()
    (tmp_path / "css/site.css").write_text('@font-face {src: url("../font.woff2?v=1")}')
    command = [sys.executable, UPLOAD_SCRIPT, "--check-only", str(tmp_path)]
    missing = subprocess.run(command, capture_output=True, env={**os.environ, "SHARE_MCP_TOKEN": ""})
    assert missing.returncode == 2 and b"font.woff2" in missing.stdout
    (tmp_path / "font.woff2").write_bytes(b"font")
    assert subprocess.run(command, capture_output=True).returncode == 0
    (tmp_path / "index.html").write_text('<img src="/image.png">')
    with CaptureServer() as server:
        assert run_upload(tmp_path, server.url).returncode == 2
        assert not server.requests


def test_upload_command_sends_archive_and_prints_upload_id(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_bytes(b"<h1>hi</h1>")

    with CaptureServer() as server:
        result = run_upload(site, server.url)

    assert result.returncode == 0, result.stderr.decode()
    payload = json.loads(result.stdout)
    assert payload["upload_id"] == "synthetic-id"
    assert "test-token-value" not in result.stdout.decode()
    assert "test-token-value" not in result.stderr.decode()

    [request] = server.requests
    assert request["headers"]["Authorization"] == "Bearer test-token-value"
    with tarfile.open(fileobj=io.BytesIO(request["body"]), mode="r:gz") as tar:
        assert "site/index.html" in tar.getnames()


def test_upload_command_does_not_follow_redirect_with_token(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_bytes(b"x")

    with CaptureServer(status=302, body=b"", location="") as target:
        with CaptureServer(status=302, body=b"", location=target.url) as origin:
            result = run_upload(site, origin.url)

    assert result.returncode == 1
    assert target.requests == []
    assert "test-token-value" not in result.stdout.decode()


def test_upload_command_requires_token(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_bytes(b"x")
    env = os.environ.copy()
    env.pop("SHARE_MCP_TOKEN", None)
    result = subprocess.run(
        [sys.executable, UPLOAD_SCRIPT, str(site), "--url", "http://127.0.0.1:9/v1/upload"],
        capture_output=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 2
    assert b"SHARE_MCP_TOKEN" in result.stdout


def test_upload_command_rejects_folder_without_index(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "page.html").write_bytes(b"x")
    with CaptureServer() as server:
        result = run_upload(site, server.url)
    assert result.returncode != 0
    assert b"index.html" in result.stdout
    assert server.requests == []


# --- catalog and skill text --------------------------------------------------


def test_catalog_reads_frontmatter_and_files(tmp_path):
    skill = tmp_path / "demo"
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\n\nBody\n", encoding="utf-8"
    )
    script = skill / "scripts" / "run.py"
    script.write_text("print('x')\n", encoding="utf-8")

    [entry] = load_catalog(tmp_path)
    assert entry.name == "demo"
    assert entry.description == "Demo skill"
    assert entry.uri == "skill://share/demo/SKILL.md"
    files = {file.rel: file for file in entry.files}
    assert set(files) == {"SKILL.md", "scripts/run.py"}
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    assert files["scripts/run.py"].digest == f"sha256:{digest}"
    assert files["scripts/run.py"].size == script.stat().st_size


def test_frontmatter_requires_closing_marker():
    assert _frontmatter("no frontmatter") == {}
    assert _frontmatter("---\nname: x\n") == {}


def test_ui_apps_have_no_external_resources_or_token():
    for uri in mcp_ui.app_uris():
        html = mcp_ui.load_app(uri)
        assert "http://" not in html
        assert "https://" not in html
        assert "cdn" not in html.lower()
        assert "Bearer" not in html
        assert "tools/call" in html
        assert "textContent" in html


# --- live MCP: skills, resources, prompts, tool metadata ---------------------


@pytest.fixture
def live(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    instance = Live(app)
    try:
        yield instance
    finally:
        instance.stop()


def rpc(live, token, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params

    async def run():
        async with httpx2.AsyncClient(timeout=30.0) as client:
            return await client.post(
                live.url + "/mcp",
                json=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json, text/event-stream",
                },
            )

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    return response.json()


def test_skills_list_and_get_match_files(live):
    token = issue(live, "viewer", ["list"])
    listed = rpc(live, token, "skills/list", {})
    skills = listed["result"]["skills"]
    names = {skill["uri"] for skill in skills}
    assert "skill://share/share-publish/SKILL.md" in names
    assert len(skills) == 5

    publish = next(skill for skill in skills if skill["uri"].endswith("share-publish/SKILL.md"))
    assert publish["frontmatter"]["name"] == "share-publish"
    manifest = {item["uri"]: item for item in publish["resources"]}
    skill_md = manifest["skill://share/share-publish/SKILL.md"]
    assert skill_md["digest"].startswith("sha256:")

    fetched = rpc(live, token, "skills/get", {"uri": "skill://share/share-publish/SKILL.md"})
    assert fetched["result"]["skill"]["resources"] == publish["resources"]

    unknown = rpc(live, token, "skills/get", {"uri": "skill://share/nope/SKILL.md"})
    assert unknown["error"]["code"] == -32602


def test_skill_resource_bytes_match_digest(live):
    token = issue(live, "viewer", ["list"])
    skills = rpc(live, token, "skills/list", {})["result"]["skills"]
    entry = next(skill for skill in skills if skill["uri"].endswith("share-publish/SKILL.md"))
    manifest = {item["uri"]: item for item in entry["resources"]}
    target = "skill://share/share-publish/SKILL.md"
    text = None
    content = rpc(live, token, "resources/read", {"uri": target})["result"]["contents"][0]
    text = content["text"]
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == manifest[target]["digest"].split(":", 1)[1]
    assert len(text.encode("utf-8")) == manifest[target]["size"]


def test_prompts_serve_the_same_skill_text(live):
    token = issue(live, "viewer", ["list"])
    prompts = rpc(live, token, "prompts/list", {})["result"]["prompts"]
    names = {prompt["name"] for prompt in prompts}
    assert {"share-publish", "share-list", "share-renew", "share-revoke", "share-manage"} <= names

    got = rpc(live, token, "prompts/get", {"name": "share-publish"})["result"]
    text = got["messages"][0]["content"]["text"]
    assert "share-publish" in text
    assert "SHARE_MCP_TOKEN" in text


def test_tools_point_at_registered_ui_resources(live):
    token = issue(live, "viewer", ["list"])
    tools = rpc(live, token, "tools/list", {})["result"]["tools"]
    by_name = {tool["name"]: tool for tool in tools}
    assert set(by_name) == {
        "list",
        "publish",
        "status",
        "revoke",
        "reissue",
        "list_links",
        "stats",
        "update",
    }
    assert "_meta" not in by_name["list_links"]
    assert "_meta" not in by_name["stats"]
    assert "_meta" not in by_name["update"]

    expected = {
        "list": "ui://share/publications",
        "publish": "ui://share/publish-result",
        "reissue": "ui://share/renew-result",
    }
    resources = {item["uri"]: item for item in rpc(live, token, "resources/list", {})["result"]["resources"]}
    for name, uri in expected.items():
        assert by_name[name]["_meta"]["ui"]["resourceUri"] == uri
        assert resources[uri]["mimeType"] == "text/html;profile=mcp-app"

    content = rpc(live, token, "resources/read", {"uri": expected["list"]})["result"]["contents"][0]
    assert content["mimeType"] == "text/html;profile=mcp-app"
    assert "ui://share/publications" not in content["text"]  # no self-referential token
