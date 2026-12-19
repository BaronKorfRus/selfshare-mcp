"""Runtime configuration loaded from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .store import (
    DEFAULT_LINK_DAYS,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_TOTAL_BYTES,
    DEFAULT_REQUEST_LIMIT_PER_BUNDLE,
    DEFAULT_REQUEST_LIMIT_PER_CLIENT,
    DEFAULT_REQUEST_WINDOW_SECONDS,
    DEFAULT_RETENTION_DAYS,
    Store,
)


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _csv(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    storage_dir: Path
    max_total_bytes: int
    max_files: int
    link_days: int
    retention_days: int
    healthz_token: str
    public_base_url: str
    trusted_proxies: tuple[str, ...]
    storage_quota_bytes: int
    request_limit_per_client: int
    request_limit_per_bundle: int
    request_window_seconds: int
    ssh_target: str
    ssh_container: str
    upload_max_bytes: int = 60 * 1024 * 1024
    upload_ttl_seconds: int = 3600
    upload_claim_seconds: int = 300
    upload_quota_per_token_count: int = 2
    upload_quota_per_token_bytes: int = 120 * 1024 * 1024
    upload_quota_service_count: int = 16
    upload_quota_service_bytes: int = 960 * 1024 * 1024
    mcp_port: int = 8765
    mcp_rate_per_ip: int = 120
    mcp_rate_per_token: int = 60
    mcp_rate_window_seconds: int = 60
    mcp_auth_fail_limit: int = 10
    mcp_auth_fail_window_seconds: int = 600
    mcp_block_seconds: int = 900
    mcp_allowed_origins: tuple[str, ...] = ()
    mcp_trusted_proxies: tuple[str, ...] = ()
    link_vault_key_file: Path | None = None
    owner_enabled: bool = False
    owner_mode: str = "shared"

    @property
    def owner_base_url(self) -> str:
        from .owner_auth import OWNER_ORIGIN

        if self.owner_mode == "isolated":
            return OWNER_ORIGIN
        if self.owner_mode != "shared":
            raise ValueError("SHARE_OWNER_MODE must be shared or isolated")
        origin = self.public_base_url.rstrip("/")
        url = urlsplit(origin)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.path or url.query or url.fragment):
            raise ValueError("Shared owner mode needs a public HTTPS origin")
        return origin + "/admin"

    def store_kwargs(self) -> dict:
        return {
            "max_total_bytes": self.max_total_bytes,
            "max_files": self.max_files,
            "link_days": self.link_days,
            "retention_days": self.retention_days,
            "request_limit_per_client": self.request_limit_per_client,
            "request_limit_per_bundle": self.request_limit_per_bundle,
            "request_window_seconds": self.request_window_seconds,
        }

    def open_vault(self):
        """The key vault, or None when this process has no key configured."""
        if self.link_vault_key_file is None:
            return None
        from .link_vault import LinkVault

        return LinkVault.from_file(str(self.link_vault_key_file))

    def open_store(self) -> Store:
        return Store(self.db_path, self.storage_dir, **self.store_kwargs(), vault=self.open_vault())

    def open_tokens(self):
        from .tokens import TokenStore

        return TokenStore(self.db_path)

    def open_uploads(self, *, now_fn=None, store: Store | None = None):
        from .uploads import Uploads

        return Uploads(
            store or self.open_store(),
            uploads_dir=self.storage_dir / ".uploads",
            max_upload_bytes=self.upload_max_bytes,
            ttl_seconds=self.upload_ttl_seconds,
            claim_seconds=self.upload_claim_seconds,
            quota_per_token_count=self.upload_quota_per_token_count,
            quota_per_token_bytes=self.upload_quota_per_token_bytes,
            quota_service_count=self.upload_quota_service_count,
            quota_service_bytes=self.upload_quota_service_bytes,
            now_fn=now_fn,
        )

    def allowed_origins(self) -> tuple[str, ...]:
        if self.mcp_allowed_origins:
            return self.mcp_allowed_origins
        return (self.public_base_url,) if self.public_base_url else ()


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("SHARE_DATA_DIR", "/data"))
    public_base_url = os.environ.get("SHARE_PUBLIC_BASE_URL", "https://share.example.org").rstrip("/")
    vault_key_file = os.environ.get("SHARE_LINK_VAULT_KEY_FILE", "").strip()
    return Settings(
        data_dir=data_dir,
        owner_mode=os.environ.get("SHARE_OWNER_MODE", "shared"),
        owner_enabled=os.environ.get("SHARE_OWNER_ENABLED", "").strip().lower() in ("1", "true"),
        db_path=Path(os.environ.get("SHARE_DB_PATH", str(data_dir / "share.sqlite3"))),
        storage_dir=Path(os.environ.get("SHARE_STORAGE_DIR", str(data_dir / "storage"))),
        max_total_bytes=_int("SHARE_MAX_TOTAL_BYTES", DEFAULT_MAX_TOTAL_BYTES),
        max_files=_int("SHARE_MAX_FILES", DEFAULT_MAX_FILES),
        link_days=_int("SHARE_LINK_DAYS", DEFAULT_LINK_DAYS),
        retention_days=_int("SHARE_RETENTION_DAYS", DEFAULT_RETENTION_DAYS),
        healthz_token=os.environ.get("HEALTHZ_TOKEN", ""),
        public_base_url=public_base_url,
        trusted_proxies=_csv("SHARE_TRUSTED_PROXIES", ("127.0.0.1", "::1")),
        storage_quota_bytes=_int("SHARE_STORAGE_QUOTA_BYTES", 5 * 1024 * 1024 * 1024),
        request_limit_per_client=_int(
            "SHARE_REQUEST_LIMIT_PER_CLIENT", DEFAULT_REQUEST_LIMIT_PER_CLIENT
        ),
        request_limit_per_bundle=_int(
            "SHARE_REQUEST_LIMIT_PER_BUNDLE", DEFAULT_REQUEST_LIMIT_PER_BUNDLE
        ),
        request_window_seconds=_int("SHARE_REQUEST_WINDOW_SECONDS", DEFAULT_REQUEST_WINDOW_SECONDS),
        ssh_target=os.environ.get("SHARE_SSH_TARGET", "selfshare-host"),
        ssh_container=os.environ.get("SHARE_SSH_CONTAINER", "selfshare"),
        upload_max_bytes=_int("SHARE_UPLOAD_MAX_BYTES", 60 * 1024 * 1024),
        upload_ttl_seconds=_int("SHARE_UPLOAD_TTL_SECONDS", 3600),
        upload_claim_seconds=_int("SHARE_UPLOAD_CLAIM_SECONDS", 300),
        upload_quota_per_token_count=_int("SHARE_UPLOAD_QUOTA_PER_TOKEN_COUNT", 2),
        upload_quota_per_token_bytes=_int(
            "SHARE_UPLOAD_QUOTA_PER_TOKEN_BYTES", 120 * 1024 * 1024
        ),
        upload_quota_service_count=_int("SHARE_UPLOAD_QUOTA_SERVICE_COUNT", 16),
        upload_quota_service_bytes=_int(
            "SHARE_UPLOAD_QUOTA_SERVICE_BYTES", 960 * 1024 * 1024
        ),
        mcp_port=_int("SHARE_MCP_PORT", 8765),
        mcp_rate_per_ip=_int("SHARE_MCP_RATE_PER_IP", 120),
        mcp_rate_per_token=_int("SHARE_MCP_RATE_PER_TOKEN", 60),
        mcp_rate_window_seconds=_int("SHARE_MCP_RATE_WINDOW_SECONDS", 60),
        mcp_auth_fail_limit=_int("SHARE_MCP_AUTH_FAIL_LIMIT", 10),
        mcp_auth_fail_window_seconds=_int("SHARE_MCP_AUTH_FAIL_WINDOW_SECONDS", 600),
        mcp_block_seconds=_int("SHARE_MCP_BLOCK_SECONDS", 900),
        mcp_allowed_origins=_csv("SHARE_MCP_ALLOWED_ORIGINS", ()),
        mcp_trusted_proxies=_csv("SHARE_MCP_TRUSTED_PROXIES", ()),
        link_vault_key_file=Path(vault_key_file) if vault_key_file else None,
    )
