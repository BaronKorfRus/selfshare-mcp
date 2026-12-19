"""Container wiring, Caddy routes and the transition script."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "compose.yaml"
CADDY = ROOT / "deploy" / "share.caddy"
INSTALL = ROOT / "deploy" / "install.sh"

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="docker is not installed")


def compose_config(tmp_path):
    workdir = tmp_path / "deploy"
    workdir.mkdir()
    shutil.copy(COMPOSE, workdir / "compose.yaml")
    (workdir / ".env").write_text(
        "SHARE_PUBLIC_BASE_URL=https://share.example\n"
        "HEALTHZ_TOKEN=synthetic\n"
        "SHARE_NOTIFIER_TOKEN=synthetic\n"
        "SYNTHETIC_LEFTOVER=synthetic\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(workdir / "compose.yaml"),
            "--project-directory",
            str(workdir),
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        timeout=120,
        env={**os.environ, "COMPOSE_PROJECT_NAME": "share-smoke"},
    )
    if result.returncode != 0:
        pytest.skip(f"docker compose config failed: {result.stderr.decode(errors='replace')}")
    return json.loads(result.stdout)


def test_compose_wires_mcp_to_the_same_image_and_volume(tmp_path):
    config = compose_config(tmp_path)
    services = config["services"]
    assert {"web", "worker", "mcp"} <= set(services)

    web = services["web"]
    mcp = services["mcp"]
    assert mcp["image"] == web["image"]
    assert mcp["command"] == ["python", "-m", "share.mcp_http"]
    assert "ports" not in mcp
    assert any(volume.get("target") == "/data" for volume in mcp.get("volumes", []))
    assert "edge" in mcp.get("networks", {})
    assert mcp["environment"]["SHARE_DATA_DIR"] == "/data"
    assert mcp["environment"]["SHARE_MCP_PORT"] == "8765"

    # The MCP container must not receive the web/worker secrets.
    assert "env_file" not in mcp
    for secret in ("HEALTHZ_TOKEN", "SHARE_NOTIFIER_TOKEN", "SHARE_NOTIFIER_URL"):
        assert secret not in mcp["environment"]
    # Only the dedicated MCP proxy allowlist is passed; web keeps its own.
    assert "SHARE_MCP_TRUSTED_PROXIES" in mcp["environment"]
    assert "SHARE_TRUSTED_PROXIES" not in mcp["environment"]

    # The link-key volume is mounted read-only into MCP only.
    key_mounts = [
        volume for volume in mcp["volumes"] if volume.get("target") == "/run/share-link-vault"
    ]
    assert len(key_mounts) == 1
    assert key_mounts[0]["source"] == "share_link_keys"
    assert key_mounts[0]["read_only"] is True
    assert mcp["environment"]["SHARE_LINK_VAULT_KEY_FILE"] == "/run/share-link-vault/link.key"
    assert config["volumes"]["share_link_keys"]["name"] == "share_link_keys"
    for name in ("web", "worker"):
        assert all(
            volume.get("target") != "/run/share-link-vault"
            for volume in services[name].get("volumes", [])
        )
        assert "SHARE_LINK_VAULT_KEY_FILE" not in services[name]["environment"]

    # The worker keeps running for deadline and upload cleanup.
    assert services["worker"]["command"] == ["python", "-m", "share.worker"]


def test_compose_services_are_hardened_and_ignore_unlisted_env(tmp_path):
    config = compose_config(tmp_path)
    services = config["services"]
    assert {"web", "worker", "mcp"} <= set(services)

    for name in ("web", "worker", "mcp"):
        service = services[name]
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert service["pids_limit"] == 64
        tmpfs = service.get("tmpfs") or []
        if isinstance(tmpfs, dict):
            assert "/tmp" in tmpfs
        else:
            assert any(str(entry).split(":", 1)[0] == "/tmp" for entry in tmpfs)
        assert "env_file" not in service
        assert "SYNTHETIC_LEFTOVER" not in service["environment"]

    assert "HEALTHZ_TOKEN" in services["web"]["environment"]
    for name in ("worker", "mcp"):
        assert "HEALTHZ_TOKEN" not in services[name]["environment"]

    assert "SHARE_NOTIFIER_TOKEN" in services["worker"]["environment"]
    assert "SHARE_NOTIFIER_URL" in services["worker"]["environment"]
    for name in ("web", "mcp"):
        assert "SHARE_NOTIFIER_TOKEN" not in services[name]["environment"]
        assert "SHARE_NOTIFIER_URL" not in services[name]["environment"]


def test_caddy_routes_only_the_three_mcp_paths():
    text = CADDY.read_text(encoding="utf-8")
    assert "handle /mcp {" in text
    assert "handle /v1/upload {" in text
    assert "handle /v1/video {" in text and "max_size 16KiB" in text
    assert text.count("selfshare-mcp:8765") == 3
    assert "reverse_proxy selfshare:8000" in text
    # Dedicated header rewritten by Caddy; Uvicorn's X-Forwarded-For is not used.
    assert "header_up X-Share-Client-IP {remote_host}" in text
    assert "X-Forwarded-For" not in text
    # Existing header policy stays in place.
    assert 'Referrer-Policy "no-referrer"' in text
    assert 'X-Robots-Tag "noindex"' in text
    # No wildcard route that would swallow public links.
    assert "handle /*" not in text


def test_install_snapshots_previous_caddy_file():
    text = INSTALL.read_text(encoding="utf-8")
    assert 'BACKUP="$CADDY_FILE.bak.$(date +%Y%m%d%H%M%S)"' in text
    assert 'cp -p "$CADDY_FILE" "$BACKUP"' in text
    assert 'install -m 0644 deploy/share.caddy "$CADDY_FILE"' in text
    assert "caddy validate" in text
    assert "caddy reload" in text
    assert "docker compose up -d --build" in text


@pytest.mark.skipif(shutil.which("sh") is None, reason="POSIX renderer")
def test_owner_routes_are_opt_in_and_redirect_is_separate():
    def render(mode):
        return subprocess.check_output(["sh",str(ROOT/"deploy/render-caddy.sh"),mode],text=True)
    assert render("off")==CADDY.read_text()
    assert "owner.share.example.org {" in render("owner")
    assert "@ownerHome" not in render("owner")
    enabled=render("redirect")
    assert "redir https://owner.share.example.org/ 302" in enabled
    assert "path /\n        method GET" in enabled
    assert "header_up -Authorization" in enabled
    assert enabled.count("handle /mcp {")==1


@pytest.mark.skipif(shutil.which("sh") is None, reason="POSIX renderer")
def test_shared_admin_routes_do_not_capture_public_links():
    shared = subprocess.check_output(
        ["sh", str(ROOT / "deploy/render-caddy.sh"), "shared"], text=True
    )
    assert "owner.share.example.org" not in shared
    assert "path / /admin\n" in shared and "redir * /admin/ 302" in shared
    assert "handle /admin/* {" in shared
    assert shared.count("handle /mcp {") == shared.count("handle /v1/upload {") == 1
    assert "reverse_proxy selfshare:8000" in shared
