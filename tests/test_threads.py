"""Threads: posting text and images (through ImgBB), retries, the login token, Settings."""
import io
from datetime import timedelta

import pytest

from app import backup, db, platforms, scheduler, settings
from app.platforms import threads
from conftest import make_image
from test_mastodon_accounts import settings_form
from test_scheduler import add_post, status
from test_web import client, form  # noqa: F401


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    naps = []
    monkeypatch.setattr(threads, "_sleep", naps.append)
    return naps


def add_image_post(name="meme.png", fmt="PNG", text="When the code works first try", alt="A surprised cat"):
    (db.UPLOAD_DIR / name).write_bytes(make_image(fmt, (640, 480)))
    pid = add_post(db.utcnow(), platforms=("threads",), text=text)
    db.execute("UPDATE posts SET image_file = ?, alt_text = ? WHERE id = ?", (name, alt, pid))
    return pid


def test_registered():
    assert "threads" in platforms.keys() and platforms.known("threads")
    p = platforms.get("threads")
    assert p.label == "Threads" and p.char_limit == 500 and p.count("🌳ab") == 3
    assert not p.is_configured()


def test_text_post(sites, threads_ready):
    pid = add_post(db.utcnow(), platforms=("threads",), text="Knock knock #jokes")
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "sent", d["error"]
    assert d["url"] == f"https://www.threads.com/@jokester/post/{d['remote_id']}"
    assert sites.threads_posts[d["remote_id"]] == {"media_type": "TEXT", "text": "Knock knock #jokes"}
    assert not sites.imgbb_uploads


def test_image_post_goes_through_imgbb(sites, threads_ready, no_waiting):
    sites.threads_status_sequence = ["IN_PROGRESS", "IN_PROGRESS"]   # Threads takes a moment to fetch it
    pid = add_image_post()
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "sent", d["error"]
    sent = sites.threads_posts[d["remote_id"]]
    assert sent == {"media_type": "IMAGE", "image_url": "https://i.ibb.co/x/meme1.jpg",
                    "text": "When the code works first try", "alt_text": "A surprised cat"}
    params, upload = sites.imgbb_uploads[0]
    assert params == {"key": "imgbbkey", "expiration": "3600"}   # ImgBB deletes it after an hour
    assert len(no_waiting) == 2


def test_webp_and_gif_become_jpeg(sites, threads_ready):
    import base64
    pid = add_image_post("anim.gif", "GIF", text="", alt="")
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "sent", d["error"]
    data = base64.b64decode(sites.imgbb_uploads[0][1]["image"])
    assert data[:3] == b"\xff\xd8\xff"
    assert sites.threads_posts[d["remote_id"]] == {"media_type": "IMAGE", "image_url": "https://i.ibb.co/x/meme1.jpg"}


def test_image_post_without_imgbb_key_fails_clearly(sites, threads_ready):
    settings.set("imgbb_key", "")
    pid = add_image_post()
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "failed" and "ImgBB API key in Settings" in d["error"]
    assert not sites.threads_containers


def test_wrong_imgbb_key(sites, threads_ready):
    settings.set("imgbb_key", "nope")
    pid = add_image_post()
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "failed" and "API key was refused" in d["error"]


def test_threads_could_not_fetch_image_is_retried(sites, threads_ready):
    sites.threads_status_sequence = ["ERROR"]
    pid = add_image_post()
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "pending" and "Image download failed" in d["error"]
    db.execute("UPDATE deliveries SET next_attempt_at = NULL")
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "sent" and len(sites.imgbb_uploads) == 2 and len(sites.threads_posts) == 1


def test_retry_after_lost_response_does_not_double_post(sites, threads_ready):
    sites.fail_next["/threads_publish"] = [502]
    pid = add_post(db.utcnow(), platforms=("threads",), text="Once only")
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "pending" and d["remote_id"] in sites.threads_containers
    # Pretend the first publish actually went through on Threads' side.
    sites.threads_containers[d["remote_id"]]["status"] = "PUBLISHED"
    db.execute("UPDATE deliveries SET next_attempt_at = NULL")
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "sent" and d["url"] == "https://www.threads.com/@jokester"
    assert len(sites.threads_containers) == 1


def test_retry_reuses_a_prepared_post(sites, threads_ready):
    sites.fail_next["/threads_publish"] = [502]
    pid = add_image_post()
    scheduler.tick()
    db.execute("UPDATE deliveries SET next_attempt_at = NULL")
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "sent" and len(sites.imgbb_uploads) == 1 and len(sites.threads_containers) == 1


def test_interrupted_send_is_retried_safely(sites, threads_ready):
    pid = add_post(db.utcnow(), platforms=("threads",))
    db.execute("UPDATE deliveries SET status = 'sending', remote_id = 'c1'")
    scheduler.recover_interrupted()
    assert status(pid)["threads"]["status"] == "pending"


def test_expired_login_is_not_retried(sites, threads_ready):
    settings.set("threads_token", "old")
    pid = add_post(db.utcnow(), platforms=("threads",))
    scheduler.tick()
    d = status(pid)["threads"]
    assert d["status"] == "failed" and "Paste a new access token" in d["error"]


def test_token_renewed_weekly(sites, threads_ready):
    now = db.utcnow()
    scheduler.keep_logins_fresh(now + timedelta(days=6))
    assert sites.threads_refreshes == 0
    scheduler.keep_logins_fresh(now + timedelta(days=8))
    assert sites.threads_refreshes == 1 and settings.get("threads_token") == "threadtok-renewed"
    assert settings.get("threads_expires")
    scheduler.keep_logins_fresh(now + timedelta(days=8, hours=1))
    assert sites.threads_refreshes == 1


def test_failed_renewal_waits_before_trying_again(sites, threads_ready):
    sites.fail_next["refresh_access_token"] = [500, 500]
    now = db.utcnow()
    scheduler.keep_logins_fresh(now + timedelta(days=8))
    scheduler.keep_logins_fresh(now + timedelta(days=8, hours=1))
    assert len(sites.fail_next["refresh_access_token"]) == 1
    scheduler.keep_logins_fresh(now + timedelta(days=9))
    assert settings.get("threads_token") == "threadtok"   # second failure
    scheduler.keep_logins_fresh(now + timedelta(days=10))
    assert settings.get("threads_token") == "threadtok-renewed"


def test_settings_save_and_test(client, sites):
    r = client.post("/settings/test/threads", data=settings_form(client, threads_token="threadtok"),
                    follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "Threads: connected as @jokester." in body and "renews it every week" in body
    assert "add an ImgBB API key too" in body
    assert settings.get("threads_user_id") == "1789" and settings.get("threads_user") == "jokester"
    assert platforms.get("threads").is_configured()

    client.post("/settings", data=settings_form(client, imgbb_key="imgbbkey"))
    assert settings.get("imgbb_key") == "imgbbkey" and settings.get("threads_token") == "threadtok-renewed"
    page = client.get("/settings").get_data(as_text=True)
    assert "Connected as <b>@jokester</b>" in page and "The login is good until" in page


def test_short_token_swapped_with_app_secret(client, sites):
    client.post("/settings/test/threads",
                data=settings_form(client, threads_token="threadtok", threads_app_secret="appsecret"))
    assert settings.get("threads_token") == "longtoken" and settings.get("threads_expires")


def test_remove_token(client, threads_ready):
    client.post("/settings", data=settings_form(client, clear_threads_token="1"))
    assert not platforms.get("threads").is_configured() and not settings.get("threads_user")


def test_post_form_offers_threads(client, threads_ready):
    page = client.get("/new").get_data(as_text=True)
    assert 'name="platform_threads"' in page and 'data-kind="threads"' in page and 'data-limit="500"' in page
    r = client.post("/new", data=form(client, platform_mastodon=None, platform_bluesky=None, platform_threads="1",
                                      text="x" * 501), follow_redirects=True)
    assert "Too long for Threads: 501 of 500" in r.get_data(as_text=True)


def test_image_post_warns_when_imgbb_missing(client, threads_ready):
    settings.set("imgbb_key", "")
    r = client.post("/new", data={**form(client, platform_mastodon=None, platform_bluesky=None, platform_threads="1"),
                                  "image": (io.BytesIO(make_image()), "meme.jpg")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "ImgBB (needed for images on Threads)" in r.get_data(as_text=True)


def test_backup_keeps_threads_keys(threads_ready):
    data = backup.create_backup("correct horse")
    db.execute("DELETE FROM settings")
    for k in ("threads_token", "imgbb_key"):
        settings.set(k, "")
    backup.restore_backup(io.BytesIO(data), "correct horse")
    assert settings.get("threads_token") == "threadtok" and settings.get("imgbb_key") == "imgbbkey"
