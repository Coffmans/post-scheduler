"""Bluesky (AT Protocol)."""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass

import regex
import requests

from .. import images, settings
from .base import Delivery, Platform, PublishError, http_error, network_error

MAX_IMAGE_BYTES = 976_000  # Bluesky's limit is 1,000,000 bytes
TID_CHARS = "234567abcdefghijklmnopqrstuvwxyz"

URL_RE = re.compile(r"(?<![\w/@.])https?://[^\s<>\"]+")
MENTION_RE = re.compile(
    r"(?<![\w@.])@((?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"[a-zA-Z](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)"
)
TAG_RE = re.compile(r"(?<![\w#&])#([^\s#]+)")
TRAILING = ".,;:!?'\"”’"


def make_tid() -> str:
    """A record key in Bluesky's TID format (time-based, sortable)."""
    micros = time.time_ns() // 1000
    v = (micros << 10) | random.randint(0, 1023)
    out = ""
    for _ in range(13):
        out = TID_CHARS[v & 31] + out
        v >>= 5
    return out


def _byte_span(text: str, start: int, end: int) -> dict:
    b0 = len(text[:start].encode("utf-8"))
    return {"byteStart": b0, "byteEnd": b0 + len(text[start:end].encode("utf-8"))}


def _trim(text: str, start: int, end: int) -> int:
    while end > start and text[end - 1] in TRAILING:
        end -= 1
    seg = text[start:end]
    while seg.endswith(")") and seg.count(")") > seg.count("("):
        end -= 1
        seg = seg[:-1]
    return end


def build_facets(text: str, resolve_handle=None) -> list[dict]:
    """Bluesky doesn't detect links, mentions or hashtags itself; mark them up."""
    facets, url_spans = [], []
    for m in URL_RE.finditer(text):
        end = _trim(text, m.start(), m.end())
        uri = text[m.start():end]
        url_spans.append((m.start(), end))
        facets.append({"index": _byte_span(text, m.start(), end),
                       "features": [{"$type": "app.bsky.richtext.facet#link", "uri": uri}]})

    def in_url(i: int) -> bool:
        return any(a <= i < b for a, b in url_spans)

    if resolve_handle:
        for m in MENTION_RE.finditer(text):
            if in_url(m.start()):
                continue
            did = resolve_handle(m.group(1))
            if did:
                facets.append({"index": _byte_span(text, m.start(), m.end()),
                               "features": [{"$type": "app.bsky.richtext.facet#mention", "did": did}]})

    for m in TAG_RE.finditer(text):
        if in_url(m.start()):
            continue
        end = _trim(text, m.start(), m.end())
        tag = text[m.start() + 1:end]
        if not tag or tag.isdigit() or len(tag) > 64:
            continue
        facets.append({"index": _byte_span(text, m.start(), end),
                       "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": tag}]})

    facets.sort(key=lambda f: f["index"]["byteStart"])
    return facets


@dataclass
class Session:
    pds: str
    did: str
    handle: str
    jwt: str


class Bluesky(Platform):
    key = "bluesky"
    kind = "bluesky"
    label = "Bluesky"
    char_limit = 300

    def count(self, text: str) -> int:
        return len(regex.findall(r"\X", text))

    @property
    def service(self) -> str:
        return (settings.get("bluesky_service") or "https://bsky.social").rstrip("/")

    def is_configured(self) -> bool:
        return bool(settings.get("bluesky_handle") and settings.get("bluesky_app_password"))

    def _call(self, method: str, url: str, ok=(200,), **kw) -> requests.Response:
        try:
            r = requests.request(method, url, timeout=60, **kw)
        except requests.RequestException as e:
            raise network_error(e, self.label)
        if r.status_code not in ok:
            raise http_error(r, self.label)
        return r

    def _login(self) -> Session:
        handle = settings.get("bluesky_handle").strip().lstrip("@")
        r = self._call("POST", f"{self.service}/xrpc/com.atproto.server.createSession",
                       json={"identifier": handle, "password": settings.get("bluesky_app_password")})
        d = r.json()
        pds = self.service
        for svc in (d.get("didDoc") or {}).get("service", []):
            if svc.get("id", "").endswith("#atproto_pds") and svc.get("serviceEndpoint"):
                pds = svc["serviceEndpoint"].rstrip("/")
        return Session(pds=pds, did=d["did"], handle=d.get("handle", handle), jwt=d["accessJwt"])

    def _auth(self, s: Session) -> dict:
        return {"Authorization": f"Bearer {s.jwt}"}

    def _resolver(self, s: Session):
        def resolve(handle: str) -> str | None:
            try:
                r = requests.get(f"{s.pds}/xrpc/com.atproto.identity.resolveHandle",
                                 params={"handle": handle}, timeout=15)
                return r.json().get("did") if r.ok else None
            except requests.RequestException:
                return None
        return resolve

    def _url(self, s: Session, rkey: str) -> str:
        return f"https://bsky.app/profile/{s.handle}/post/{rkey}"

    def test(self) -> str:
        return "@" + self._login().handle

    def publish(self, post: dict, delivery: Delivery) -> tuple[str, str | None]:
        s = self._login()

        # We pick the record key ourselves and save it first. If a retry finds a
        # post with that key already exists, the earlier attempt went through.
        if delivery.remote_id:
            r = self._call("GET", f"{s.pds}/xrpc/com.atproto.repo.getRecord", ok=(200, 400, 404),
                           params={"repo": s.did, "collection": "app.bsky.feed.post",
                                   "rkey": delivery.remote_id}, headers=self._auth(s))
            if r.status_code == 200:
                return delivery.remote_id, self._url(s, delivery.remote_id)
            rkey = delivery.remote_id
        else:
            rkey = make_tid()
            delivery.remember(rkey)

        text = post["text"]
        record = {
            "$type": "app.bsky.feed.post",
            "text": text,
            "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
        }
        facets = build_facets(text, self._resolver(s))
        if facets:
            record["facets"] = facets

        if post.get("image_path"):
            data, mime, (w, h) = images.prepare(post["image_path"], MAX_IMAGE_BYTES)
            up = self._call("POST", f"{s.pds}/xrpc/com.atproto.repo.uploadBlob", data=data,
                            headers={**self._auth(s), "Content-Type": mime})
            record["embed"] = {
                "$type": "app.bsky.embed.images",
                "images": [{"alt": post.get("alt_text") or "", "image": up.json()["blob"],
                            "aspectRatio": {"width": w, "height": h}}],
            }

        self._call("POST", f"{s.pds}/xrpc/com.atproto.repo.createRecord", headers=self._auth(s),
                   json={"repo": s.did, "collection": "app.bsky.feed.post", "rkey": rkey,
                         "record": record})
        return rkey, self._url(s, rkey)
