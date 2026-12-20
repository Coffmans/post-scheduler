"""Tumblr: signing in, posting, scheduling on Tumblr, and backups."""
import io
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from app import backup, db, platforms, scheduler, settings
from app.platforms import tumblr
from conftest import make_image
from test_mastodon_accounts import settings_form
from test_scheduler import add_post, status
from test_web import client, form  # noqa: F401


def test_signature_matches_the_oauth_reference_example(monkeypatch):
    # The worked example from Twitter's "Creating a signature" guide (OAuth 1.0a, HMAC-SHA1).
    monkeypatch.setattr(tumblr.secrets, "token_hex", lambda n: "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg")
    monkeypatch.setattr(tumblr.time, "time", lambda: 1318622958)
    header = tumblr.oauth_header(
        "POST", "https://api.twitter.com/1.1/statuses/update.json",
        "xvz1evFS4wEEPTGEFPHBog", "kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
        "370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb", "LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
        params={"include_entities": "true", "status": "Hello Ladies + Gentlemen, a signed OAuth request!"})
    assert 'oauth_signature="hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D"' in header


def test_text_becomes_paragraphs_with_links():
    blocks = tumblr.text_blocks("Knock knock.\n\nRead more at https://example.com/jokes. #puns")
    assert [b["text"] for b in blocks] == ["Knock knock.", "Read more at https://example.com/jokes. #puns"]
    assert blocks[1]["formatting"] == [{"start": 13, "end": 38, "type": "link", "url": "https://example.com/jokes"}]
    assert "formatting" not in blocks[0]


def test_hashtags_become_tags():
    assert tumblr.hashtags("Ha #puns #DadJokes #puns #2024 https://x.com/#anchor") == ["puns", "DadJokes"]


def test_counts_each_paragraph():
    t = tumblr.Tumblr()
    assert t.count("ab\nabcd\n") == 4 and t.count("🌳") == 1


def test_connect_flow(client, sites):
    r = client.post("/settings/tumblr/connect", data=settings_form(
        client, tumblr_consumer_key="ck", tumblr_consumer_secret="cs"))
    assert r.status_code == 302
    dest = urlparse(r.headers["Location"])
    assert dest.netloc == "www.tumblr.com" and parse_qs(dest.query) == {"oauth_token": ["temp"]}
    auth = sites.calls[-1][2]["headers"]["Authorization"]
    assert 'oauth_callback="http%3A%2F%2Flocalhost%2Fsettings%2Ftumblr%2Fcallback"' in auth

    r = client.get("/settings/tumblr/callback?oauth_token=temp&oauth_verifier=v", follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "Connected to Tumblr as jokester, posting to jokester." in body
    assert "pick another of your blogs" in body
    assert 'oauth_verifier="v"' in sites.calls[-2][2]["headers"]["Authorization"]
    assert settings.get("tumblr_token") == "usertok" and settings.get("tumblr_token_secret") == "usersecret"
    assert platforms.get("tumblr").is_configured()
    assert '<option value="puns-only"' in body

    # Picking another blog.
    client.post("/settings", data=settings_form(client, tumblr_consumer_key="ck", tumblr_blog="puns-only"))
    assert settings.get("tumblr_blog") == "puns-only"
    client.post("/settings", data=settings_form(client, tumblr_consumer_key="ck", tumblr_blog="someone-else"))
    assert settings.get("tumblr_blog") == "puns-only"


def test_connect_when_tumblr_refuses_the_callback_address(client, sites):
    sites.tumblr_refuse_callback = True
    r = client.post("/settings/tumblr/connect", data=settings_form(
        client, tumblr_consumer_key="ck", tumblr_consumer_secret="cs"))
    assert urlparse(r.headers["Location"]).netloc == "www.tumblr.com"
    tries = [c for c in sites.calls if c[1].endswith("request_token")]
    assert len(tries) == 2 and "oauth_callback" not in tries[1][2]["headers"]["Authorization"]
    r = client.get("/settings/tumblr/callback?oauth_token=temp&oauth_verifier=v", follow_redirects=True)
    assert "Connected to Tumblr" in r.get_data(as_text=True)


def test_callback_rejects_a_stale_or_refused_sign_in(client, sites):
    settings.set("tumblr_consumer_key", "ck")
    settings.set("tumblr_consumer_secret", "cs")
    r = client.get("/settings/tumblr/callback?oauth_token=temp&oauth_verifier=v", follow_redirects=True)
    assert "had expired" in r.get_data(as_text=True)
    r = client.get("/settings/tumblr/callback?oauth_token=temp", follow_redirects=True)
    assert "permission wasn&#39;t given" in r.get_data(as_text=True)
    assert not settings.get("tumblr_token")


def test_connect_needs_app_keys(client, sites):
    r = client.post("/settings/tumblr/connect", data=settings_form(client), follow_redirects=True)
    assert "consumer key and secret first" in r.get_data(as_text=True)
    assert not sites.calls


def test_changing_app_key_disconnects(client, tumblr_ready):
    client.post("/settings", data=settings_form(client, tumblr_consumer_key="other"))
    assert not settings.get("tumblr_token") and not platforms.get("tumblr").is_configured()


def test_disconnect(client, tumblr_ready):
    client.post("/settings", data=settings_form(client, tumblr_consumer_key="ck", tumblr_disconnect="1"))
    assert not settings.get("tumblr_token") and settings.get("tumblr_consumer_secret") == "cs"


def test_post_now_with_link_and_tags(sites, tumblr_ready):
    pid = add_post(db.utcnow(), platforms=("tumblr",), text="New joke! https://example.com #puns")
    scheduler.tick()
    d = status(pid)["tumblr"]
    assert d["status"] == "sent" and d["url"] == f"https://www.tumblr.com/jokester/{d['remote_id']}"
    sent = sites.tumblr_posts[d["remote_id"]]
    assert sent["blog"] == "jokester" and sent["body"]["state"] == "published"
    assert sent["body"]["tags"] == "puns"
    assert sent["body"]["content"][0]["formatting"][0]["url"] == "https://example.com"


def test_post_with_image(sites, tumblr_ready):
    (db.UPLOAD_DIR / "cat.png").write_bytes(make_image("PNG", (640, 480)))
    pid = add_post(db.utcnow(), platforms=("tumblr",), text="")
    db.execute("UPDATE posts SET image_file = 'cat.png', alt_text = 'A cat' WHERE id = ?", (pid,))
    scheduler.tick()
    d = status(pid)["tumblr"]
    assert d["status"] == "sent"
    sent = sites.tumblr_posts[d["remote_id"]]
    image = sent["body"]["content"][0]
    assert image["alt_text"] == "A cat"
    assert image["media"] == [{"type": "image/png", "identifier": "image", "width": 640, "height": 480}]
    assert sent["image"][2] == "image/png" and sent["image"][1][:4] == b"\x89PNG"


def test_far_future_post_is_scheduled_on_tumblr(sites, tumblr_ready):
    when = db.utcnow() + timedelta(hours=2)
    pid = add_post(when, platforms=("tumblr",))
    scheduler.tick()
    d = status(pid)["tumblr"]
    assert d["status"] == "scheduled_remote" and d["remote_id"].startswith("jokester/")
    body = next(iter(sites.tumblr_posts.values()))["body"]
    assert body["state"] == "queue" and body["publish_on"] == when.isoformat()

    scheduler.tick(when + timedelta(minutes=2))       # still queued on Tumblr
    assert status(pid)["tumblr"]["status"] == "scheduled_remote"
    for p in sites.tumblr_posts.values():
        p["body"]["state"] = "published"               # Tumblr publishes it
    scheduler.tick(when + timedelta(minutes=3))
    assert status(pid)["tumblr"]["status"] == "sent"


def test_moving_a_post_takes_it_back_from_tumblr(client, sites, tumblr_ready):
    pid = add_post(db.utcnow() + timedelta(hours=2), platforms=("tumblr",))
    scheduler.tick()
    assert len(sites.tumblr_posts) == 1
    settings.set("tumblr_blog", "puns-only")   # a different blog picked since: the old copy is still found
    new_time = (db.utcnow() + timedelta(hours=3)).isoformat()
    r = client.post(f"/api/posts/{pid}/move", json={"start": new_time}, headers={"X-CSRF-Token": client.csrf})
    assert r.get_json()["ok"]
    assert not sites.tumblr_posts and status(pid)["tumblr"]["status"] == "pending"


def test_post_form_offers_tumblr(client, tumblr_ready):
    page = client.get("/new").get_data(as_text=True)
    assert 'name="platform_tumblr"' in page and 'data-limit="4096"' in page
    r = client.post("/new", data=form(client, platform_mastodon=None, platform_bluesky=None, platform_tumblr="1",
                                      text="x" * 5000), follow_redirects=True)
    assert "Too long for Tumblr: 5000 of 4096" in r.get_data(as_text=True)


def test_test_connection_refreshes_blogs(client, sites, tumblr_ready):
    settings.set("tumblr_blogs", "[]")
    r = client.post("/settings/test/tumblr", data=settings_form(client, tumblr_consumer_key="ck"),
                    follow_redirects=True)
    assert "Tumblr: connected as jokester, posting to jokester." in r.get_data(as_text=True)
    assert len(platforms.get("tumblr").blogs()) == 2


def test_rejected_login_message(sites, tumblr_ready):
    sites.fail_next["/posts"] = [401]
    pid = add_post(db.utcnow(), platforms=("tumblr",))
    scheduler.tick()
    d = status(pid)["tumblr"]
    assert d["status"] == "failed" and "Connect Tumblr" in d["error"]


def test_backup_keeps_tumblr_keys(tumblr_ready):
    data = backup.create_backup("correct horse")
    assert b"usersecret" not in data
    db.execute("DELETE FROM settings")
    for k in ("tumblr_consumer_secret", "tumblr_token", "tumblr_token_secret"):
        settings.set(k, "")
    backup.restore_backup(io.BytesIO(data), "correct horse")
    assert settings.get("tumblr_token") == "usertok" and settings.get("tumblr_token_secret") == "usersecret"
    assert settings.get("tumblr_consumer_secret") == "cs" and settings.get("tumblr_consumer_key") == "ck"
    assert platforms.get("tumblr").is_configured() and settings.get("tumblr_blog") == "jokester"
