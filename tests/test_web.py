import re
from datetime import datetime, timedelta

import pytest

from app import create_app, db, scheduler
from conftest import make_image


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(scheduler, "poke", lambda: None)
    app = create_app()
    app.testing = True
    c = app.test_client()
    html = c.get("/new").get_data(as_text=True)
    c.csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    return c


def form(client, **kw):
    when = datetime.now() + timedelta(days=1)
    data = {"csrf": client.csrf, "date": when.strftime("%Y-%m-%d"), "time": "09:00",
            "text": "Why did the scarecrow win an award?", "alt_text": "",
            "platform_mastodon": "1", "platform_bluesky": "1", "action": "schedule"}
    data.update(kw)
    return {k: v for k, v in data.items() if v is not None}


def test_create_and_list(client, configured):
    r = client.post("/new", data=form(client), follow_redirects=True)
    assert r.status_code == 200 and "Scheduled for" in r.get_data(as_text=True)
    assert "scarecrow" in client.get("/list").get_data(as_text=True)
    post = db.one("SELECT * FROM posts")
    local = db.parse(post["scheduled_at"]).astimezone()
    assert (local.hour, local.minute) == (9, 0)
    assert len(db.rows("SELECT * FROM deliveries")) == 2


def test_missing_csrf_rejected(client):
    assert client.post("/new", data={**form(client), "csrf": "nope"}).status_code == 400


def test_validation_errors(client, configured):
    r = client.post("/new", data=form(client, text="x" * 301))
    assert r.status_code == 400 and "Too long for Bluesky" in r.get_data(as_text=True)
    r = client.post("/new", data=form(client, date="2020-01-01"))
    assert "already passed" in r.get_data(as_text=True)
    r = client.post("/new", data=form(client, text="", platform_mastodon=None, platform_bluesky=None))
    body = r.get_data(as_text=True)
    assert "Write something" in body and "at least one site" in body


def test_mastodon_counts_links_as_23(client, configured):
    text = "y" * 280 + " https://example.com/" + "z" * 100
    r = client.post("/new", data=form(client, text=text, platform_bluesky=None), follow_redirects=True)
    assert "Scheduled for" in r.get_data(as_text=True)


def test_image_upload_edit_and_delete(client, configured):
    import io
    data = form(client)
    data["image"] = (io.BytesIO(make_image()), "meme.jpg")
    client.post("/new", data=data, content_type="multipart/form-data")
    post = db.one("SELECT * FROM posts")
    assert post["image_file"] and (db.UPLOAD_DIR / post["image_file"]).exists()

    r = client.post(f"/posts/{post['id']}/edit",
                    data=form(client, text="edited", remove_image="1", platform_bluesky=None, **{"from": "list"}),
                    follow_redirects=True)
    assert "edited" in r.get_data(as_text=True)  # came from the List, so back to the List
    assert not (db.UPLOAD_DIR / post["image_file"]).exists()
    assert [d["platform"] for d in db.rows("SELECT * FROM deliveries")] == ["mastodon"]

    client.post(f"/posts/{post['id']}/delete", data={"csrf": client.csrf})
    assert db.rows("SELECT * FROM posts") == []


def test_edit_pulls_back_fosstodon_scheduled_copy(client, configured, sites):
    client.post("/new", data=form(client))
    scheduler.tick()
    assert len(sites.scheduled) == 1
    pid = db.one("SELECT id FROM posts")["id"]
    client.post(f"/posts/{pid}/edit", data=form(client, text="new joke"))
    assert sites.scheduled == {}
    scheduler.tick()
    assert [b["status"] for b in sites.scheduled.values()] == ["new joke"]


def test_post_now(client, configured, sites):
    r = client.post("/new", data=form(client, action="now", date="", time=""), follow_redirects=True)
    assert "Posting now" in r.get_data(as_text=True)
    scheduler.tick()
    assert len(sites.statuses) == 1 and len(sites.bsky_records) == 1


def test_settings_save_and_test(client, sites):
    r = client.post("/settings/test/bluesky", data={
        "csrf": client.csrf, "mastodon_instance": "https://fosstodon.org", "mastodon_char_limit": "500",
        "bluesky_handle": "me.bsky.social", "bluesky_app_password": "abcd", "bluesky_service": "https://bsky.social",
        "late_policy": "send", "late_minutes": "10", "port": "8080"}, follow_redirects=True)
    assert "connected as @me.bsky.social" in r.get_data(as_text=True)
    r = client.get("/settings").get_data(as_text=True)
    assert "abcd" not in r and "Saved. Leave blank" in r


def test_delete_from_edit_page_returns_to_that_calendar_week(client, configured):
    client.post("/new", data=form(client))
    post = db.one("SELECT * FROM posts")
    page = client.get(f"/posts/{post['id']}/edit?from=calendar").get_data(as_text=True)
    assert f"/posts/{post['id']}/delete" in page and 'form="delete-form"' in page
    assert "delete-form" not in client.get("/new").get_data(as_text=True)
    date = form(client)["date"]
    r = client.post(f"/posts/{post['id']}/delete", data={"csrf": client.csrf, "date": date, "from": "calendar"})
    assert r.location.endswith(f"/calendar?date={date}")
    assert "Deleted the post for" in client.get(r.location).get_data(as_text=True)
    assert db.rows("SELECT * FROM posts") == []


def test_delete_from_list_returns_to_list(client, configured):
    client.post("/new", data=form(client))
    pid = db.one("SELECT id FROM posts")["id"]
    r = client.post(f"/posts/{pid}/delete", data={"csrf": client.csrf, "from": "list"})
    assert r.location.endswith("/list")
