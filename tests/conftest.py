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
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text if text is not None else json.dumps(self._body)
        self.ok = status < 400

    def json(self):
        return self._body


class FakeSites:
    """Pretends to be Mastodon servers (Fosstodon, me.dm), Bluesky and Tumblr."""

    def __init__(self):
        self.calls = []
        self.statuses = []          # published Mastodon statuses
        self.scheduled = {}         # Mastodon scheduled statuses by id
        self.idem = {}
        self.bsky_records = {}      # rkey -> record
        self.fail_next = {}         # path fragment -> list of status codes to return
        self.counter = 100
        self.limits = {"fosstodon.org": 500, "me.dm": 1000}   # max characters per Mastodon server
        self.tumblr_posts = {}      # id -> {"blog", "body", "image"}
        self.tumblr_refuse_callback = False
        self.imgbb_uploads = []     # (params, form) of each ImgBB upload
        self.threads_containers = {}  # id -> {"fields", "status"}
        self.threads_posts = {}     # media id -> container fields
        self.threads_status_sequence = []   # statuses to report before FINISHED
        self.threads_refreshes = 0

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for frag, codes in self.fail_next.items():
            if frag in url and codes:
                return FakeResp(codes.pop(0), {"error": "boom", "message": "boom"})
        self.counter += 1
        if "tumblr.com" in url:
            return self.tumblr(method, url, **kw)
        if "imgbb.com" in url:
            return self.imgbb(method, url, **kw)
        if "graph.threads.com" in url:
            return self.threads(method, url, **kw)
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

    def tumblr(self, method, url, **kw):
        assert kw["headers"]["Authorization"].startswith("OAuth ") and kw["headers"]["User-Agent"]
        if url == "https://www.tumblr.com/oauth/request_token":
            if self.tumblr_refuse_callback and "oauth_callback" in kw["headers"]["Authorization"]:
                return FakeResp(400, text="Disallowed oauth_callback specified.")
            return FakeResp(200, text="oauth_token=temp&oauth_token_secret=tempsecret&oauth_callback_confirmed=true")
        if url == "https://www.tumblr.com/oauth/access_token":
            return FakeResp(200, text="oauth_token=usertok&oauth_token_secret=usersecret")
        path = url.split("/v2", 1)[1]
        if path == "/user/info":
            return FakeResp(200, {"response": {"user": {"name": "jokester", "blogs": [
                {"name": "jokester", "title": "Daily Jokes", "primary": True},
                {"name": "puns-only", "title": "Puns", "primary": False}]}}})
        parts = path.split("/")   # ['', 'blog', name, ...]
        blog = parts[2]
        if method == "POST" and parts[3:] == ["posts"]:
            if "files" in kw:
                body = json.loads(kw["files"]["json"][1])
                image = kw["files"]["image"]
            else:
                body, image = kw["json"], None
            pid = str(9_000_000 + self.counter)
            self.tumblr_posts[pid] = {"blog": blog, "body": body, "image": image}
            return FakeResp(201, {"meta": {"status": 201}, "response": {"id": pid}})
        if method == "GET" and parts[3] == "posts":
            p = self.tumblr_posts.get(parts[4])
            if not p:
                return FakeResp(404, {"meta": {"status": 404, "msg": "Not Found"}, "response": []})
            queued = p["body"].get("state") == "queue"
            return FakeResp(200, {"response": {"id": parts[4], **({"queued_state": "scheduled"} if queued else {})}})
        if method == "POST" and parts[3:] == ["post", "delete"]:
            if self.tumblr_posts.pop(kw["data"]["id"], None) is None:
                return FakeResp(404, {"meta": {"status": 404, "msg": "Not Found"}, "response": []})
            return FakeResp(200, {"response": {"id": kw["data"]["id"]}})
        raise AssertionError(f"unexpected Tumblr call {method} {url}")


    def imgbb(self, method, url, **kw):
        assert method == "POST" and url == "https://api.imgbb.com/1/upload"
        if kw["params"].get("key") != "imgbbkey":
            return FakeResp(400, {"status_code": 400, "error": {"message": "Invalid API v1 key.", "code": 100}})
        self.imgbb_uploads.append((kw["params"], kw["data"]))
        n = len(self.imgbb_uploads)
        return FakeResp(200, {"data": {"id": f"img{n}", "url": f"https://i.ibb.co/x/meme{n}.jpg",
                                       "delete_url": f"https://ibb.co/img{n}/del"}, "success": True, "status": 200})

    def threads(self, method, url, **kw):
        fields = dict(kw.get("params") or kw.get("data") or {})
        token = fields.pop("access_token", None)
        path = url.split("graph.threads.com", 1)[1]
        if path == "/refresh_access_token":
            self.threads_refreshes += 1
            return FakeResp(200, {"access_token": f"{token}-renewed", "token_type": "bearer", "expires_in": 5183944})
        if path == "/access_token":
            if fields.get("client_secret") != "appsecret":
                return FakeResp(400, {"error": {"message": "Error validating client secret.", "code": 101}})
            return FakeResp(200, {"access_token": "longtoken", "token_type": "bearer", "expires_in": 5183944})
        assert path.startswith("/v1.0/"), path
        if token not in ("threadtok", "longtoken", "threadtok-renewed"):
            return FakeResp(400, {"error": {"message": "Error validating access token", "code": 190}})
        path = path[len("/v1.0"):]
        if path == "/me":
            return FakeResp(200, {"id": "1789", "username": "jokester"})
        if method == "POST" and path.endswith("/threads"):
            cid = f"c{self.counter}"
            self.threads_containers[cid] = {"fields": fields, "status": "IN_PROGRESS"}
            return FakeResp(200, {"id": cid})
        if method == "POST" and path.endswith("/threads_publish"):
            c = self.threads_containers[fields["creation_id"]]
            assert c["status"] == "FINISHED"
            c["status"] = "PUBLISHED"
            mid = f"m{self.counter}"
            self.threads_posts[mid] = c["fields"]
            return FakeResp(200, {"id": mid})
        obj = path.lstrip("/")
        if obj in self.threads_containers:
            c = self.threads_containers[obj]
            if c["status"] == "IN_PROGRESS":
                c["status"] = self.threads_status_sequence.pop(0) if self.threads_status_sequence else "FINISHED"
            return FakeResp(200, {"id": obj, "status": c["status"],
                                  **({"error_message": "Image download failed"} if c["status"] == "ERROR" else {})})
        if obj in self.threads_posts:
            return FakeResp(200, {"id": obj, "permalink": f"https://www.threads.com/@jokester/post/{obj}"})
        return FakeResp(400, {"error": {"message": "Unsupported get request", "code": 100}})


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
def tumblr_ready():
    settings.set("tumblr_consumer_key", "ck")
    settings.set("tumblr_consumer_secret", "cs")
    settings.set("tumblr_token", "usertok")
    settings.set("tumblr_token_secret", "usersecret")
    settings.set("tumblr_blog", "jokester")
    settings.set("tumblr_blogs", json.dumps([{"name": "jokester", "title": "Daily Jokes", "primary": True},
                                             {"name": "puns-only", "title": "Puns", "primary": False}]))


@pytest.fixture
def threads_ready():
    from app.platforms.threads import Threads
    Threads().new_token("threadtok")
    settings.set("threads_user", "jokester")
    settings.set("threads_user_id", "1789")
    settings.set("imgbb_key", "imgbbkey")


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
