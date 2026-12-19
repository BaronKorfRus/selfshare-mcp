"""Background worker: periodically deliver access requests and purge data."""

from __future__ import annotations

import logging
import os
import time

from .config import Settings, load_settings
from .owner_auth import OwnerAuth
from .jobs import Notifier, NotifierTransientError, WebhookNotifier, run_once

log = logging.getLogger("share.worker")


class UnconfiguredNotifier:
    """Retries forever until a real notifier is configured; never drops."""

    def __init__(self) -> None:
        self._warned = False

    def send(self, notification) -> bool:
        if not self._warned:
            log.error("SHARE_NOTIFIER_URL is not configured; access requests stay queued")
            self._warned = True
        raise NotifierTransientError("notifier is not configured")


def build_notifier(settings: Settings | None = None, *, environ=None) -> Notifier:
    environ = environ if environ is not None else os.environ
    url = environ.get("SHARE_NOTIFIER_URL", "").strip()
    if not url:
        return UnconfiguredNotifier()
    return WebhookNotifier(url, token=environ.get("SHARE_NOTIFIER_TOKEN", "").strip())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = load_settings()
    store = settings.open_store()
    uploads = settings.open_uploads()
    owner = OwnerAuth(settings.db_path)
    from . import video_api, video_provider
    from .video_store import Videos
    videos = Videos(store, settings.public_base_url, video_provider)
    import threading
    from . import thumbnails
    threading.Thread(target=thumbnails.run, args=(store, settings.public_base_url, video_api.enabled),
                     daemon=True).start()
    notifier = build_notifier(settings)
    interval = int(os.environ.get("SHARE_WORKER_INTERVAL", "60"))
    log.info("worker started, interval=%ss", interval)
    while True:
        try:
            report = run_once(store, notifier, uploads=uploads)
            owner.cleanup()
            if video_api.enabled():
                videos.tick()
            if (
                report.sent
                or report.retried
                or report.dropped
                or report.purged
                or report.uploads_purged
                or report.content_cleaned
                or report.events_purged
            ):
                log.info(
                    "run: sent=%s retried=%s dropped=%s purged=%s uploads_purged=%s"
                    " content_cleaned=%s events_purged=%s",
                    report.sent,
                    report.retried,
                    report.dropped,
                    report.purged,
                    report.uploads_purged,
                    report.content_cleaned,
                    report.events_purged,
                )
        except Exception:
            log.exception("worker run failed")
        time.sleep(interval)


if __name__ == "__main__":
    main()
