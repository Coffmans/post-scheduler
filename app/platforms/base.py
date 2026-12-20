from __future__ import annotations

import requests


class PublishError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


def http_error(resp: requests.Response, label: str) -> PublishError:
    msg = ""
    try:
        body = resp.json()
        msg = body.get("message") or body.get("error") or ""
    except Exception:
        msg = (resp.text or "")[:200]
    code = resp.status_code
    retryable = code in (408, 429) or code >= 500
    if code in (401, 403):
        msg = f"login was rejected ({msg or 'unauthorized'}). Check Settings"
    return PublishError(f"{label}: {msg or 'request failed'} (HTTP {code})", retryable)


def network_error(e: Exception, label: str) -> PublishError:
    return PublishError(f"{label}: couldn't connect ({e.__class__.__name__})", retryable=True)


class Delivery:
    """What a platform needs to know about one delivery attempt."""

    def __init__(self, id: int, remote_id: str | None = None, remember=None):
        self.id = id
        self.remote_id = remote_id
        self._remember = remember

    def remember(self, remote_id: str) -> None:
        """Save an id before calling the API, so a retry can avoid duplicates."""
        self.remote_id = remote_id
        if self._remember:
            self._remember(remote_id)


class Platform:
    key = ""
    kind = ""   # which counting rules the page uses: "mastodon" or "bluesky"
    supports_remote_schedule = False

    @property
    def label(self) -> str:
        return self.key

    @property
    def char_limit(self) -> int:
        raise NotImplementedError

    def count(self, text: str) -> int:
        raise NotImplementedError

    def is_configured(self) -> bool:
        raise NotImplementedError

    def test(self) -> str:
        """Log in and return the account name, or raise PublishError."""
        raise NotImplementedError

    def publish(self, post: dict, delivery: Delivery) -> tuple[str, str | None]:
        """Publish now. Returns (remote_id, url)."""
        raise NotImplementedError

    # Optional: let the site itself publish at the scheduled time.
    def schedule_remote(self, post: dict, delivery: Delivery) -> str:
        raise NotImplementedError

    def cancel_remote(self, remote_id: str) -> None:
        raise NotImplementedError

    def check_remote(self, remote_id: str) -> str:
        """'pending' if still waiting, 'published' if gone from the queue."""
        raise NotImplementedError
