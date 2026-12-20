"""Threads (Meta's Threads API).

Signing in: the user makes a free Meta developer app with the Threads use case,
adds themselves as a Threads tester, generates an access token in the app's
dashboard and pastes it into Settings. Tokens last 60 days; the app renews the
token by itself every week, so it keeps working as long as the PC is on now
and then.

Images: Threads can't take an uploaded file. It wants the address of an image
already on the web, which it copies when the post is made. So the app first
puts the image on ImgBB (see imagehost.py), set to delete itself an hour later.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

import requests

from .. import db, images, imagehost, settings
from .base import Delivery, Platform, PublishError, network_error

log = logging.getLogger(__name__)

API = "https://graph.threads.com/v1.0"
TOKEN_API = "https://graph.threads.com"
CHAR_LIMIT = 500
MAX_IMAGE_BYTES = 8 * 1024 * 1024          # Threads' limit; JPEG or PNG only
REFRESH_AFTER = timedelta(days=7)          # renew the 60-day token once it's a week old
RETRY_REFRESH_AFTER = timedelta(hours=12)  # after a failed renewal, wait this long
WAIT_SECONDS = 120                         # how long to wait for Threads to fetch the image
POLL_SECONDS = 3
RATE_LIMIT_CODES = {4, 17, 32, 613}
_sleep = time.sleep                        # replaced in tests


class Threads(Platform):
    key = "threads"
    kind = "threads"
    label = "Threads"
    char_limit = CHAR_LIMIT

    def count(self, text: str) -> int:
        return len(text)

    def is_configured(self) -> bool:
        return bool(settings.get("threads_token").strip())

    @property
    def username(self) -> str:
        return settings.get("threads_user")

    # ---- HTTP ----
    def _error(self, r: requests.Response) -> PublishError:
        msg, code = "", None
        try:
            err = r.json().get("error") or {}
            if isinstance(err, dict):
                msg = err.get("error_user_msg") or err.get("message") or ""
                code = err.get("code")
            else:
                msg = str(err)
        except Exception:
            msg = (r.text or "")[:200]
        status = r.status_code
        if code == 190 or status == 401:
            return PublishError(f"{self.label}: the login expired or was turned off ({msg or 'invalid token'}). "
                                "Paste a new access token in Settings", False)
        retryable = status in (408, 429) or status >= 500 or code in RATE_LIMIT_CODES
        return PublishError(f"{self.label}: {msg or 'request failed'} (HTTP {status})", retryable)

    def _call(self, method: str, url: str, ok=(200,), **kw) -> dict:
        try:
            r = requests.request(method, url, timeout=60, **kw)
        except requests.RequestException as e:
            raise network_error(e, self.label)
        if r.status_code not in ok:
            raise self._error(r)
        try:
            body = r.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    def _api(self, method: str, path: str, **fields) -> dict:
        if not self.is_configured():
            raise PublishError(f"{self.label}: no access token yet. Add one in Settings", False)
        fields["access_token"] = settings.get("threads_token").strip()
        if method == "GET":
            return self._call(method, API + path, params=fields)
        return self._call(method, API + path, data=fields)

    def _uid(self) -> str:
        return settings.get("threads_user_id") or "me"

    # ---- the login token ----
    def new_token(self, token: str) -> None:
        """A token pasted in Settings. Its age isn't known, so count it as new."""
        settings.set("threads_token", token)
        settings.set("threads_token_at", db.iso(db.utcnow()))
        for k in ("threads_expires", "threads_refresh_tried", "threads_user", "threads_user_id"):
            settings.set(k, "")

    def _save_token(self, body: dict) -> None:
        settings.set("threads_token", body["access_token"])
        now = db.utcnow()
        settings.set("threads_token_at", db.iso(now))
        try:
            settings.set("threads_expires", db.iso(now + timedelta(seconds=int(body["expires_in"]))))
        except (KeyError, TypeError, ValueError):
            settings.set("threads_expires", "")

    def make_long_lived(self) -> bool:
        """Swap a 1-hour token for a 60-day one, if the app secret was given. True if it worked."""
        secret = settings.get("threads_app_secret").strip()
        if not secret or not self.is_configured():
            return False
        try:
            body = self._call("GET", f"{TOKEN_API}/access_token", params={
                "grant_type": "th_exchange_token", "client_secret": secret,
                "access_token": settings.get("threads_token").strip()})
        except PublishError as e:
            log.info("Threads token exchange didn't work (it may already be a 60-day token): %s", e)
            return False
        if not body.get("access_token"):
            return False
        self._save_token(body)
        return True

    def refresh(self) -> None:
        """Renew the token for another 60 days. Raises PublishError if Threads says no."""
        body = self._call("GET", f"{TOKEN_API}/refresh_access_token", params={
            "grant_type": "th_refresh_token", "access_token": settings.get("threads_token").strip()})
        if not body.get("access_token"):
            raise PublishError(f"{self.label}: Threads didn't return a renewed token")
        self._save_token(body)
        log.info("Renewed the Threads login; good until %s", settings.get("threads_expires"))

    def keep_fresh(self, now=None) -> None:
        """Renew the token once it's a week old. Called by the scheduler; quiet if it fails."""
        if not self.is_configured():
            return
        now = now or db.utcnow()
        got = settings.get("threads_token_at")
        tried = settings.get("threads_refresh_tried")
        if not got:
            settings.set("threads_token_at", db.iso(now))
            return
        if now - db.parse(got) < REFRESH_AFTER:
            return
        if tried and now - db.parse(tried) < RETRY_REFRESH_AFTER:
            return
        settings.set("threads_refresh_tried", db.iso(now))
        try:
            self.refresh()
        except PublishError as e:
            log.warning("Couldn't renew the Threads login yet: %s", e)

    def expires(self) -> str:
        return settings.get("threads_expires")

    # ---- Test connection ----
    def test(self) -> str:
        exchanged = self.make_long_lived()
        me = self._api("GET", "/me", fields="id,username")
        settings.set("threads_user_id", str(me.get("id") or ""))
        settings.set("threads_user", me.get("username") or "")
        if not exchanged and not self.expires():
            # Renewing also tells us when the token runs out. A token under a day old
            # can't be renewed yet; that's fine, the scheduler tries again later.
            try:
                self.refresh()
            except PublishError as e:
                log.info("Threads token not renewed during test: %s", e)
        return "@" + (me.get("username") or "?")

    # ---- posting ----
    def _profile_url(self) -> str | None:
        return f"https://www.threads.com/@{self.username}" if self.username else None

    def _status(self, container_id: str) -> tuple[str, str]:
        try:
            body = self._api("GET", f"/{container_id}", fields="status,error_message")
        except PublishError as e:
            if e.retryable:
                raise
            return "MISSING", str(e)
        return body.get("status") or "MISSING", body.get("error_message") or ""

    def _create(self, post: dict) -> str:
        fields = {"media_type": "TEXT", "text": post["text"]}
        if post.get("image_path"):
            # Always re-encoded: that strips hidden details such as GPS location
            # before the image goes on a public host, and turns GIF or WebP into JPEG/PNG.
            data, mime, _ = images.prepare(post["image_path"], MAX_IMAGE_BYTES, max_dim=2048)
            fields = {"media_type": "IMAGE", "image_url": imagehost.upload(data)}
            if post["text"]:
                fields["text"] = post["text"]
            if post.get("alt_text"):
                fields["alt_text"] = post["alt_text"]
        body = self._api("POST", f"/{self._uid()}/threads", **fields)
        if not body.get("id"):
            raise PublishError(f"{self.label}: Threads didn't accept the post")
        return str(body["id"])

    def _wait(self, container_id: str) -> str:
        deadline = time.monotonic() + WAIT_SECONDS
        while True:
            state, why = self._status(container_id)
            if state in ("FINISHED", "PUBLISHED"):
                return state
            if state == "ERROR":
                raise PublishError(f"{self.label}: Threads couldn't prepare the post ({why or 'no reason given'})")
            if state in ("EXPIRED", "MISSING"):
                raise PublishError(f"{self.label}: Threads lost the prepared post; it will be tried again")
            if time.monotonic() > deadline:
                raise PublishError(f"{self.label}: Threads is still processing the image; it will be tried again")
            _sleep(POLL_SECONDS)

    def publish(self, post: dict, delivery: Delivery) -> tuple[str, str | None]:
        self.keep_fresh()
        # A post goes out in two steps: make a "container", then publish it. The
        # container's id is saved first, so a retry can tell whether it went out.
        container = None
        if delivery.remote_id:
            state, _ = self._status(delivery.remote_id)
            if state == "PUBLISHED":
                return delivery.remote_id, self._profile_url()
            if state in ("FINISHED", "IN_PROGRESS"):
                container = delivery.remote_id
        if not container:
            container = self._create(post)
            delivery.remember(container)
        if self._wait(container) == "PUBLISHED":
            return container, self._profile_url()
        body = self._api("POST", f"/{self._uid()}/threads_publish", creation_id=container)
        media_id = str(body.get("id") or "")
        if not media_id:
            raise PublishError(f"{self.label}: Threads didn't say whether the post was made")
        url = self._profile_url()
        try:
            url = self._api("GET", f"/{media_id}", fields="permalink").get("permalink") or url
        except PublishError:
            pass
        return media_id, url
