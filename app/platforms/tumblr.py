"""Tumblr (API v2, Neue Post Format).

Signing in uses OAuth 1.0a: the user registers a free app at
https://www.tumblr.com/oauth/apps, pastes its two keys into Settings and clicks
Connect Tumblr once. The keys Tumblr hands back don't expire.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, urlencode

import requests

from .. import images, settings
from .base import Delivery, Platform, PublishError, network_error

API = "https://api.tumblr.com/v2"
REQUEST_TOKEN_URL = "https://www.tumblr.com/oauth/request_token"
AUTHORIZE_URL = "https://www.tumblr.com/oauth/authorize"
ACCESS_TOKEN_URL = "https://www.tumblr.com/oauth/access_token"
USER_AGENT = "PostScheduler/1.0"   # Tumblr asks every app to send one, the same every time
MAX_IMAGE_BYTES = 10 * 1024 * 1024
CHAR_LIMIT = 4096                  # Tumblr's limit for one paragraph (text block)

URL_RE = re.compile(r"(?<![\w/@.])https?://[^\s<>\"]+")
TAG_RE = re.compile(r"(?<![\w#&])#(\w[\w-]*)")
TRAILING = ".,;:!?'\"”’"


# ---- OAuth 1.0a signing -----------------------------------------------------

def _enc(s: str) -> str:
    return quote(str(s), safe="~")


def oauth_header(method: str, url: str, consumer_key: str, consumer_secret: str,
                 token: str = "", token_secret: str = "", params: dict | None = None,
                 extra: dict | None = None) -> str:
    """The Authorization header for one request (HMAC-SHA1, as Tumblr requires).

    params are the query or form parameters, which are signed too. extra holds
    oauth_ parameters for the sign-in steps (oauth_callback, oauth_verifier).
    """
    oauth = {
        "oauth_consumer_key": consumer_key,
        "oauth_nonce": secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_version": "1.0",
        **(extra or {}),
    }
    if token:
        oauth["oauth_token"] = token
    pairs = sorted((_enc(k), _enc(v)) for k, v in [*oauth.items(), *(params or {}).items()])
    base = "&".join([method.upper(), _enc(url), _enc("&".join(f"{k}={v}" for k, v in pairs))])
    key = f"{_enc(consumer_secret)}&{_enc(token_secret)}"
    oauth["oauth_signature"] = base64.b64encode(
        hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{_enc(k)}="{_enc(v)}"' for k, v in sorted(oauth.items()))


# ---- post content -----------------------------------------------------------

def _trim(text: str, start: int, end: int) -> int:
    while end > start and text[end - 1] in TRAILING:
        end -= 1
    seg = text[start:end]
    while seg.endswith(")") and seg.count(")") > seg.count("("):
        end -= 1
        seg = seg[:-1]
    return end


def text_blocks(text: str) -> list[dict]:
    """One NPF text block per line, with web addresses made into links.

    Tumblr doesn't turn addresses into links by itself when posting through
    the API. Indexes count Unicode code points, as Python's do."""
    blocks = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        block = {"type": "text", "text": line}
        links = []
        for m in URL_RE.finditer(line):
            end = _trim(line, m.start(), m.end())
            links.append({"start": m.start(), "end": end, "type": "link", "url": line[m.start():end]})
        if links:
            block["formatting"] = links
        blocks.append(block)
    return blocks


def hashtags(text: str) -> list[str]:
    """#hashtags in the text, which Tumblr shows as the post's tags."""
    seen, out = set(), []
    for m in TAG_RE.finditer(text):
        if any(a.start() <= m.start() < a.end() for a in URL_RE.finditer(text)):
            continue
        tag = m.group(1).rstrip("-_")
        if tag and not tag.isdigit() and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def _publish_on(iso_utc: str) -> str:
    return datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).isoformat()


# ---- the platform -----------------------------------------------------------

class Tumblr(Platform):
    key = "tumblr"
    kind = "tumblr"
    label = "Tumblr"
    char_limit = CHAR_LIMIT
    supports_remote_schedule = True

    def count(self, text: str) -> int:
        # The limit applies to each line (paragraph) on its own.
        return max((len(line) for line in text.split("\n")), default=0)

    @property
    def blog(self) -> str:
        return settings.get("tumblr_blog").strip()

    def has_app_keys(self) -> bool:
        return bool(settings.get("tumblr_consumer_key") and settings.get("tumblr_consumer_secret"))

    def is_connected(self) -> bool:
        return self.has_app_keys() and bool(settings.get("tumblr_token") and settings.get("tumblr_token_secret"))

    def is_configured(self) -> bool:
        return self.is_connected() and bool(self.blog)

    def blogs(self) -> list[dict]:
        """The blogs found at the last sign-in or Test connection: [{name, title}]."""
        try:
            return json.loads(settings.get("tumblr_blogs") or "[]")
        except ValueError:
            return []

    # ---- HTTP ----
    def _app(self) -> tuple[str, str]:
        return settings.get("tumblr_consumer_key").strip(), settings.get("tumblr_consumer_secret").strip()

    def _send(self, method: str, url: str, auth: str, ok=(200, 201), **kw) -> requests.Response:
        headers = {"Authorization": auth, "User-Agent": USER_AGENT, **kw.pop("headers", {})}
        try:
            r = requests.request(method, url, headers=headers, timeout=60, **kw)
        except requests.RequestException as e:
            raise network_error(e, self.label)
        if r.status_code not in ok:
            raise self._error(r)
        return r

    def _error(self, r: requests.Response) -> PublishError:
        msg = ""
        try:
            body = r.json()
            errs = body.get("errors") or []
            if errs and isinstance(errs[0], dict):
                msg = errs[0].get("detail") or errs[0].get("title") or ""
            msg = msg or (body.get("meta") or {}).get("msg") or ""
        except Exception:
            msg = (r.text or "")[:200]
        code = r.status_code
        retryable = code in (408, 429) or code >= 500
        if code == 401:
            msg = f"login was rejected ({msg or 'unauthorized'}). Click Connect Tumblr in Settings again"
        return PublishError(f"{self.label}: {msg or 'request failed'} (HTTP {code})", retryable)

    def _api(self, method: str, path: str, ok=(200, 201), params: dict | None = None,
             form: dict | None = None, **kw) -> dict:
        """A signed call to the API. Returns the "response" part of Tumblr's answer."""
        if not self.is_connected():
            raise PublishError(f"{self.label}: not connected yet. Click Connect Tumblr in Settings", False)
        ck, cs = self._app()
        url = API + path
        auth = oauth_header(method, url, ck, cs, settings.get("tumblr_token"), settings.get("tumblr_token_secret"),
                            params={**(params or {}), **(form or {})})
        if form is not None:
            kw["data"] = form
        r = self._send(method, url, auth, ok=ok, params=params, **kw)
        try:
            resp = r.json().get("response")
        except (ValueError, AttributeError):
            return {}
        return resp if isinstance(resp, dict) else {}

    # ---- signing in (Settings → Connect Tumblr) ----
    def start_connect(self, callback_url: str) -> tuple[str, str, str]:
        """Step 1: ask Tumblr for temporary keys. Returns (page to send the user to, token, secret)."""
        ck, cs = self._app()
        auth = oauth_header("POST", REQUEST_TOKEN_URL, ck, cs, extra={"oauth_callback": callback_url})
        r = self._send("POST", REQUEST_TOKEN_URL, auth, ok=(200, 400))
        if r.status_code == 400 and "callback" in (r.text or "").lower():
            # Tumblr may refuse a callback address sent with the request (for example one on
            # localhost). Without one, it uses the Default callback URL set on the app.
            auth = oauth_header("POST", REQUEST_TOKEN_URL, ck, cs)
            r = self._send("POST", REQUEST_TOKEN_URL, auth, ok=(200, 400))
            if r.status_code == 400 and "callback" in (r.text or "").lower():
                raise PublishError(f"{self.label}: Tumblr refused the callback address. Set the app's "
                                   f"Default callback URL to {callback_url}", False)
        if r.status_code != 200:
            raise self._error(r)
        d = dict(parse_qsl(r.text))
        if "oauth_token" not in d:
            raise PublishError(f"{self.label}: Tumblr didn't accept the app's keys", False)
        return f"{AUTHORIZE_URL}?{urlencode({'oauth_token': d['oauth_token']})}", d["oauth_token"], d["oauth_token_secret"]

    def finish_connect(self, temp_token: str, temp_secret: str, verifier: str) -> None:
        """Step 2: after the user said yes on Tumblr, swap the temporary keys for lasting ones."""
        ck, cs = self._app()
        auth = oauth_header("GET", ACCESS_TOKEN_URL, ck, cs, temp_token, temp_secret,
                            extra={"oauth_verifier": verifier})
        r = self._send("GET", ACCESS_TOKEN_URL, auth, ok=(200,))
        d = dict(parse_qsl(r.text))
        if not d.get("oauth_token") or not d.get("oauth_token_secret"):
            raise PublishError(f"{self.label}: Tumblr didn't return the login keys", False)
        settings.set("tumblr_token", d["oauth_token"])
        settings.set("tumblr_token_secret", d["oauth_token_secret"])

    def disconnect(self) -> None:
        for k in ("tumblr_token", "tumblr_token_secret"):
            settings.set(k, "")
        settings.set("tumblr_user", "")

    def refresh_blogs(self) -> list[dict]:
        """Read the account's blogs, remember them, and pick the main one if none is chosen."""
        user = self._api("GET", "/user/info").get("user") or {}
        blogs = [{"name": b.get("name", ""), "title": b.get("title") or b.get("name", ""),
                  "primary": bool(b.get("primary"))} for b in user.get("blogs") or [] if b.get("name")]
        settings.set("tumblr_blogs", json.dumps(blogs))
        settings.set("tumblr_user", user.get("name", ""))
        names = [b["name"] for b in blogs]
        if self.blog not in names:
            primary = next((b["name"] for b in blogs if b["primary"]), names[0] if names else "")
            settings.set("tumblr_blog", primary)
        return blogs

    def test(self) -> str:
        self.refresh_blogs()
        who = settings.get("tumblr_user") or "?"
        return f"{who}, posting to {self.blog}" if self.blog else who

    # ---- posting ----
    def _url(self, post_id: str) -> str:
        return f"https://www.tumblr.com/{self.blog}/{post_id}"

    def _create(self, post: dict, extra: dict) -> str:
        body = {"content": text_blocks(post["text"]), **extra}
        tags = hashtags(post["text"])
        if tags:
            body["tags"] = ",".join(tags)
        files = None
        if post.get("image_path"):
            path = post["image_path"]
            fmt, w, h = images.info(path)
            if path.stat().st_size <= MAX_IMAGE_BYTES and fmt in images.MIME:
                data, mime = images.original(path)
            else:
                data, mime, (w, h) = images.prepare(path, MAX_IMAGE_BYTES, max_dim=4096)
            image = {"type": "image", "media": [{"type": mime, "identifier": "image", "width": w, "height": h}]}
            if post.get("alt_text"):
                image["alt_text"] = post["alt_text"]
            body["content"].insert(0, image)
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}
            files = {"json": (None, json.dumps(body), "application/json"),
                     "image": ("image" + ext.get(mime, ".jpg"), data, mime)}
        path = f"/blog/{self.blog}/posts"
        if files:
            resp = self._api("POST", path, files=files)
        else:
            resp = self._api("POST", path, json=body)
        if not resp.get("id"):
            raise PublishError(f"{self.label}: Tumblr didn't say whether the post was made")
        return str(resp["id"])

    def publish(self, post: dict, delivery: Delivery) -> tuple[str, str | None]:
        post_id = self._create(post, {"state": "published"})
        return post_id, self._url(post_id)

    def schedule_remote(self, post: dict, delivery: Delivery) -> str:
        # "queue" with a publish_on time makes a scheduled post on Tumblr itself.
        # The blog is kept with the id, in case another blog is picked later.
        post_id = self._create(post, {"state": "queue", "publish_on": _publish_on(post["scheduled_at"])})
        return f"{self.blog}/{post_id}"

    def _split(self, remote_id: str) -> tuple[str, str]:
        blog, _, post_id = remote_id.rpartition("/")
        return blog or self.blog, post_id

    def cancel_remote(self, remote_id: str) -> None:
        blog, post_id = self._split(remote_id)
        self._api("POST", f"/blog/{blog}/post/delete", ok=(200, 404), form={"id": post_id})

    def check_remote(self, remote_id: str) -> str:
        blog, post_id = self._split(remote_id)
        resp = self._api("GET", f"/blog/{blog}/posts/{post_id}", ok=(200, 404))
        return "pending" if resp.get("queued_state") else "published"
