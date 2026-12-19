"""Mini-apps rendered inside a chat host that supports MCP Apps.

Each app is one HTML document served as a ``ui://share/...`` resource with the
``text/html;profile=mcp-app`` MIME type. The documents share one CSS block and
one host bridge; no external resources are loaded and no token is embedded.
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

PUBLICATIONS_URI = "ui://share/publications"
PUBLISH_RESULT_URI = "ui://share/publish-result"
RENEW_RESULT_URI = "ui://share/renew-result"

_APPS = {
    PUBLICATIONS_URI: "publications.html",
    PUBLISH_RESULT_URI: "publish-result.html",
    RENEW_RESULT_URI: "renew-result.html",
}


def load_app(uri: str) -> str:
    name = _APPS[uri]
    html = (HERE / name).read_text(encoding="utf-8")
    css = (HERE / "app.css").read_text(encoding="utf-8")
    bridge = (HERE / "bridge.js").read_text(encoding="utf-8")
    return html.replace("{{CSS}}", css).replace("{{BRIDGE}}", bridge)


def app_uris() -> dict[str, str]:
    return dict(_APPS)
