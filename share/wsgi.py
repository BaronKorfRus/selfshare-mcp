"""Gunicorn entrypoint for the public share web app."""

from __future__ import annotations

import os

from .config import load_settings
from .web import create_app

_settings = load_settings()

app = create_app(
    _settings.open_store(),
    healthz_token=_settings.healthz_token,
    trusted_proxies=_settings.trusted_proxies,
    storage_quota_bytes=_settings.storage_quota_bytes,
    download_limit=int(os.environ.get("SHARE_DOWNLOAD_LIMIT", "16")),
    miss_limit=int(os.environ.get("SHARE_MISS_LIMIT", "30")),
    base_url=_settings.public_base_url,
    shared_owner=_settings.owner_enabled and _settings.owner_mode == "shared",
)
