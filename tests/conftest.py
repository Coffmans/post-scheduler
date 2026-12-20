import io
import json
import os
import sys
from pathlib import Path

import pytest
from PIL import Image

os.environ["POSTSCHED_NO_KEYRING"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, settings  # noqa: E402


class FakeResp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = json.dumps(self._body)
        self.ok = status < 400

    def json(self):
        return self._body


class FakeSites:
    """Pretends to be Mastodon servers (Fosstodon, me.dm) and Bluesky."""

    def __init__(self):
        self.calls = []
        self.statuses = []          # published Mastodon statuses
        self.scheduled = {}         # Mastodon scheduled statuses by id
        self.idem = {}
        self.bsky_records = {}      # rkey -> record
        self.fail_next = {}         # path fragment -> list of status codes to return
        self.counter = 100
        self.limits = {"fosstodon.org": 500, "me.dm": 1000}   # max characters per Mastodon server

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for frag, codes in self.fail_next.items():
            if frag in url and codes:
                return FakeResp(codes.pop(0), {"error": "boom", "message": "boom"})
        self.counter += 1
        # --- Mastodon ---
        if url.endswith("/api/v2/instance"):
            host = url.split("/")[2]
            return FakeResp(200, {"domain": host, "configuration": {"statuses": {
                "max_characters": self.limits.get(host, 500)}}})
        if url.endswith("/api/v1/accounts/verify_credentials"):
            return FakeResp(200, {"acct": "tester"})
        if url.endswith("/api/v2/media"):
            return FakeResp(200, {"id": f"m{self.counter}"})
        if url.endswith("/api/v1/statuses"):
            key = kw.get("headers", {}).get("Idempotency-Key")
            if key in self.idem:
                return FakeResp(200, self.idem[key])
            body = kw["json"]
            if "scheduled_at" in body:
                sid = str(self.counter)
                self.scheduled[sid] = body
                resp = {"id": sid, "scheduled_at": body["scheduled_at"]}
            else:
                self.statuses.append(body)
                resp = {"id": str(self.counter), "url": f"https://fosstodon.org/@tester/{self.counter}"}
            self.idem[key] = resp
            return FakeResp(200, resp)
        if "/api/v1/scheduled_statuses/" in url:
            sid = url.rsplit("/", 1)[1]
            if sid not in self.scheduled:
                return FakeResp(404, {"error": "Record not found"})
            if method == "DELETE":
                del self.scheduled[sid]
            return FakeResp(200, {"id": sid})
        # --- Bluesky ---
        if url.endswith("com.atproto.server.createSession"):
            return FakeResp(200, {"did": "did:plc:me", "handle": "me.bsky.social", "accessJwt": "jwt"})
        if url.endswith("com.atproto.identity.resolveHandle"):
            return FakeResp(200, {"did": "did:plc:friend"})
        if url.endswith("com.atproto.repo.uploadBlob"):
            assert len(kw["data"]) <= 1_000_000
            return FakeResp(200, {"blob": {"$type": "blob", "size": len(kw["data"])}})
        if url.endswith("com.atproto.repo.getRecord"):
            rkey = kw["params"]["rkey"]
            if rkey in self.bsky_records:
                return FakeResp(200, {"value": self.bsky_records[rkey]})
            return FakeResp(400, {"error": "RecordNotFound"})
        if url.endswith("com.atproto.repo.createRecord"):
            self.bsky_records[kw["json"]["rkey"]] = kw["json"]["record"]
            return FakeResp(200, {"uri": "at://x", "cid": "y"})
        raise AssertionError(f"unexpected call {method} {url}")


@pytest.fixture
def sites(monkeypatch):
    fake = FakeSites()
    import requests
    monkeypatch.setattr(requests, "request", fake.request)
    monkeypatch.setattr(requests, "get", lambda url, **kw: fake.request("GET", url, **kw))
    return fake


@pytest.fixture(autouse=True)
def data_dir(tmp_path):
    db.configure(tmp_path)
    db.init()
    yield tmp_path


@pytest.fixture
def configured():
    settings.set("mastodon_token", "tok")
    settings.set("bluesky_handle", "me.bsky.social")
    settings.set("bluesky_app_password", "pw")


def make_image(fmt="JPEG", size=(800, 600), noise=False):
    im = Image.new("RGB", size, (200, 100, 50))
    if noise:
        im = Image.effect_noise(size, 100).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, fmt, quality=100)
    return buf.getvalue()
