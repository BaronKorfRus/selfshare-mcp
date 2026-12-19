"""Periodic queue processing: deliver access requests and purge expired data.

The notifier is a small protocol so the live transport can be a webhook, a
Telegram bot, or a test stub. ``event_id`` is stable per request and is sent
as an idempotency key when the transport supports one; a transport without
idempotency may duplicate a message if it fails after sending but before
confirming.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from . import audit
from .store import PendingNotification, Store

UTC = timezone.utc

RETRY_BASE_SECONDS = 60
RETRY_MAX_SECONDS = 3600
WORKER_HEARTBEAT = "worker"


@dataclass(frozen=True)
class Notification:
    event_id: str
    request_id: str
    bundle_id: str
    link_id: str
    title: str
    username: str
    requested_at: datetime


class NotifierTransientError(Exception):
    """The notifier could not confirm delivery; the item should be retried."""


class Notifier(Protocol):
    def send(self, notification: Notification) -> bool: ...


@dataclass
class RunReport:
    sent: int = 0
    retried: int = 0
    dropped: int = 0
    purged: int = 0
    uploads_purged: int = 0
    content_cleaned: int = 0
    events_purged: int = 0


def _notification(item: PendingNotification) -> Notification:
    return Notification(
        event_id=item.event_id,
        request_id=item.request_id,
        bundle_id=item.bundle_id,
        link_id=item.link_id,
        title=item.title,
        username=item.username,
        requested_at=item.created_at,
    )


def _backoff_seconds(attempts: int) -> int:
    return min(RETRY_BASE_SECONDS * (2 ** max(attempts, 0)), RETRY_MAX_SECONDS)


def run_once(
    store: Store,
    notifier: Notifier,
    *,
    now: datetime | None = None,
    uploads=None,
) -> RunReport:
    current = now or datetime.now(UTC)
    report = RunReport()

    deadline = time.monotonic() + 15
    for item in store.pending_notifications(now=current):
        if time.monotonic() >= deadline:
            break
        if not store.request_window_open(item.link_id, now=current):
            # The form window closed before delivery: stop trying and drop the
            # stored nickname.
            store.drop_request(item.request_id)
            report.dropped += 1
            continue
        try:
            confirmed = notifier.send(_notification(item))
        except NotifierTransientError:
            confirmed = False
        except Exception:
            confirmed = False
        if confirmed:
            store.mark_sent(item.request_id, now=current)
            report.sent += 1
        else:
            retry_at = current + timedelta(seconds=_backoff_seconds(item.attempts))
            store.mark_retry(item.request_id, now=current, next_attempt=retry_at)
            report.retried += 1

    report.purged = store.purge(now=current)
    report.content_cleaned = store.cleanup_content_dirs()
    if uploads is not None:
        report.uploads_purged = uploads.purge_expired(now=current)["uploads"]
    # Only the event log expires; the last-use time stays on the token card.
    report.events_purged = audit.purge(store.db_path, now=current)
    store.beat(WORKER_HEARTBEAT, now=now or datetime.now(UTC))
    return report


class WebhookNotifier:
    """POST a user event to an HTTP notifier endpoint.

    Contract: ``POST <url>`` with a JSON body and ``Idempotency-Key:
    <event_id>``. Any 2xx confirms delivery; anything else is transient.
    """

    def __init__(self, url: str, *, token: str = "", timeout: float = 5.0) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout

    def send(self, notification: Notification) -> bool:
        body = json.dumps(
            {
                "event_id": notification.event_id,
                "kind": "share.access_request",
                "publication_id": notification.bundle_id,
                "title": notification.title,
                "tg_username": notification.username,
                "requested_at": notification.requested_at.isoformat(),
            },
            ensure_ascii=False,
        ).encode()
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Idempotency-Key": notification.event_id,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return 200 <= response.status < 300
        except (urllib.error.URLError, OSError) as exc:
            raise NotifierTransientError(str(exc)) from exc


class RecordingNotifier:
    """In-memory notifier for tests and dry runs."""

    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def send(self, notification: Notification) -> bool:
        self.sent.append(notification)
        return True
