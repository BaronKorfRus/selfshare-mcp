"""Local checks for the install script's Caddy rollback.

The script is executed with stub ``docker`` and ``install`` shell functions, so
nothing touches a real host, VPS or container runtime.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

WRAPPER = """\
docker() {
  printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
  case "$*" in
    *"caddy validate"*) return "${FAKE_VALIDATE_EXIT:-0}" ;;
    *"caddy reload"*) return "${FAKE_RELOAD_EXIT:-0}" ;;
    *) return 0 ;;
  esac
}

install() {
  # install -m MODE SOURCE TARGET
  mkdir -p "$(dirname "$4")"
  cp "$3" "$4"
}

export -f docker install
bash "$INSTALL_SCRIPT"
"""


def find_bash():
    candidates = [
        os.environ.get("GIT_BASH"),
        r"C:\Program Files\Git\bin\bash.exe",
        shutil.which("bash"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


pytestmark = pytest.mark.skipif(find_bash() is None, reason="no bash available")


def run_install(tmp_path, *, validate_exit=0, reload_exit=0, previous=None):
    root = tmp_path / "root"
    (root / "deploy").mkdir(parents=True)
    script = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8").replace("\r\n", "\n")
    (root / "deploy" / "install.sh").write_text(script, encoding="utf-8", newline="\n")
    shutil.copy(ROOT / "deploy" / "share.caddy", root / "deploy" / "share.caddy")
    (root / ".env").write_text("SHARE_PUBLIC_BASE_URL=https://share.example\n", encoding="utf-8")

    sites = tmp_path / "sites"
    sites.mkdir()
    target = sites / "share.caddy"
    if previous is not None:
        target.write_bytes(previous)

    log = tmp_path / "docker.log"
    log.write_text("", encoding="utf-8")
    wrapper = tmp_path / "run-install.sh"
    wrapper.write_text(WRAPPER, encoding="utf-8", newline="\n")

    env = os.environ.copy()
    env.update(
        {
            "INSTALL_SCRIPT": (root / "deploy" / "install.sh").as_posix(),
            "CADDY_DIR": sites.as_posix(),
            "CADDY_COMPOSE": (tmp_path / "edge-compose.yml").as_posix(),
            "FAKE_DOCKER_LOG": log.as_posix(),
            "FAKE_VALIDATE_EXIT": str(validate_exit),
            "FAKE_RELOAD_EXIT": str(reload_exit),
        }
    )
    result = subprocess.run(
        [find_bash(), wrapper.as_posix()],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result, target, log.read_text(encoding="utf-8")


def test_install_succeeds_and_installs_the_new_site(tmp_path):
    result, target, log = run_install(tmp_path, previous=b"old site\n")

    assert result.returncode == 0, result.stderr
    assert target.read_text(encoding="utf-8") == (
        ROOT / "deploy" / "share.caddy"
    ).read_text(encoding="utf-8")
    assert "caddy validate" in log
    assert "caddy reload" in log
    backups = list(target.parent.glob("*.bak.*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "old site\n"


def test_validate_failure_restores_the_previous_site(tmp_path):
    result, target, log = run_install(tmp_path, validate_exit=1, previous=b"old site\n")

    assert result.returncode != 0
    assert target.read_text(encoding="utf-8") == "old site\n"
    assert "restored previous Caddy site file" in result.stderr
    # A recovery reload of the restored configuration was attempted.
    assert log.count("caddy reload") >= 1


def test_reload_failure_restores_the_previous_site_and_config(tmp_path):
    result, target, log = run_install(tmp_path, reload_exit=1, previous=b"old site\n")

    assert result.returncode != 0
    assert target.read_text(encoding="utf-8") == "old site\n"
    assert "restoring the previous configuration" in result.stderr
    # validate, failed reload, then a reload of the restored file
    assert log.count("caddy validate") == 1
    assert log.count("caddy reload") >= 2


def test_failure_without_previous_site_removes_the_new_file(tmp_path):
    result, target, _ = run_install(tmp_path, validate_exit=1, previous=None)

    assert result.returncode != 0
    assert not target.exists()
    assert "removed the Caddy site file added by this attempt" in result.stderr
