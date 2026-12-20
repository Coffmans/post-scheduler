"""Mastodon (Fosstodon, me.dm or any other server). One instance per account."""
from __future__ import annotations

import re
import time
import uuid
from urllib.parse import urlparse

import requests

from .. import images, settings
from .base import Delivery, Platform, PublishError, http_error, network_error

URL_RE = re.compile(r"https?://[^\s<>\"]+")
MENTION_RE = re.compile(r"(@[\w.]+)@[\w.-]+\w")
MAX_UPLOAD = 8 * 1024 * 1024


DEFAULT_LIMIT = 500


def normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "https://" + url
    return url


def label_for(base: str) -> str:
    """A short name from the server address: fosstodon.org -> Fosstodon, me.dm -> me.dm."""
    host = urlparse(base).hostname or ""
    if not host:
        return "Mastodon"
    first = host.split(".")[0]
    return first.capitalize() if len(first) > 3 else host


class Mastodon(Platform):
    kind = "mastodon"
    supports_remote_schedule = True

    def __init__(self, key: str = "mastodon"):
        self.key = key

    def setting(self, name: str) -> str:
        return settings.get(f"{self.key}_{name}")

    # ---- settings ----
    @property
    def base(self) -> str:
        return normalize_url(self.setting("instance"))

    @property
    def label(self) -> str:
        return self.setting("name").strip() or label_for(self.base)

    @property
    def char_limit(self) -> int:
        try:
            return int(self.setting("char_limit"))
        except ValueError:
            return DEFAULT_LIMIT

    def fetch_char_limit(self) -> int | None:
        """Ask the server for its post length limit and remember it. None if it can't say."""
        limit = None
        for path in ("/api/v2/instance", "/api/v1/instance"):
            try:
                r = requests.get(self.base + path, timeout=15)
                if not r.ok:
                    continue
                info = r.json()
                limit = (((info.get("configuration") or {}).get("statuses") or {}).get("max_characters")
                         or info.get("max_toot_chars"))
            except (requests.RequestException, ValueError, AttributeError):
                continue
            if limit:
                break
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return None
        if limit > 0:
            settings.set(f"{self.key}_char_limit", str(limit))
            return limit
        return None

    def count(self, text: str) -> int:
        # Mastodon counts every link as 23 characters, and mentions without the domain.
        text = URL_RE.sub("x" * 23, text)
        text = MENTION_RE.sub(r"\1", text)
        return len(text)

    def is_configured(self) -> bool:
        return bool(self.base and self.setting("token"))

    # ---- HTTP ----
    def _req(self, method: str, path: str, ok=(200,), **kw) -> requests.Response:
        headers = kw.pop("headers", {})
        headers["Authorization"] = f"Bearer {self.setting('token')}"
        try:
            r = requests.request(method, self.base + path, headers=headers, timeout=60, **kw)
        except requests.RequestException as e:
            raise network_error(e, self.label)
        if r.status_code not in ok:
            raise http_error(r, self.label)
        return r

    def test(self) -> str:
        acct = self._req("GET", "/api/v1/accounts/verify_credentials").json()
        self.fetch_char_limit()
        return "@" + acct.get("acct", "?")

    def _upload(self, post: dict) -> list[str]:
        path = post.get("image_path")
        if not path:
            return []
        fmt, _, _ = images.info(path)
        if path.stat().st_size <= MAX_UPLOAD and fmt in images.MIME:
            data, mime = images.original(path)
        else:
            data, mime, _ = images.prepare(path, MAX_UPLOAD, max_dim=4096)
        r = self._req(
            "POST", "/api/v2/media", ok=(200, 202),
            files={"file": ("image" + images.ALLOWED.get(fmt, ".jpg"), data, mime)},
            data={"description": post.get("alt_text") or ""},
        )
        media = r.json()
        if r.status_code == 202:  # still processing: wait for it
            for _ in range(30):
                time.sleep(2)
                chk = self._req("GET", f"/api/v1/media/{media['id']}", ok=(200, 206))
                if chk.status_code == 200:
                    break
            else:
                raise PublishError(f"{self.label}: image processing timed out")
        return [media["id"]]

    def _status_body(self, post: dict, media_ids: list[str]) -> dict:
        body = {"status": post["text"], "visibility": "public"}
        if media_ids:
            body["media_ids"] = media_ids
        return body

    def publish(self, post: dict, delivery: Delivery) -> tuple[str, str | None]:
        media_ids = self._upload(post)
        # The Idempotency-Key makes a retry return the first post instead of posting twice.
        key = f"postsched-{delivery.id}-{post['updated_at']}"
        r = self._req("POST", "/api/v1/statuses", json=self._status_body(post, media_ids),
                      headers={"Idempotency-Key": key})
        status = r.json()
        return str(status["id"]), status.get("url")

    def schedule_remote(self, post: dict, delivery: Delivery) -> str:
        media_ids = self._upload(post)
        body = self._status_body(post, media_ids)
        body["scheduled_at"] = post["scheduled_at"]
        # A fresh key every time: reusing one could hand back a copy we already cancelled.
        r = self._req("POST", "/api/v1/statuses", json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
        return str(r.json()["id"])

    def cancel_remote(self, remote_id: str) -> None:
        self._req("DELETE", f"/api/v1/scheduled_statuses/{remote_id}", ok=(200, 404))

    def check_remote(self, remote_id: str) -> str:
        r = self._req("GET", f"/api/v1/scheduled_statuses/{remote_id}", ok=(200, 404))
        return "pending" if r.status_code == 200 else "published"
