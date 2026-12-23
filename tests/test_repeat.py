"""Weekly repeats: one form makes a series of ordinary posts."""
import io
import sqlite3
import time
from datetime import datetime, timedelta

import pytest

from app import db, scheduler
from conftest import make_image
from test_web import client, form  # noqa: F401


def posts():
    return db.rows("SELECT * FROM posts ORDER BY scheduled_at")


def make_series(client, weeks="3", **kw):  # noqa: F811
    return client.post("/new", data=form(client, repeat="1", repeat_weeks=weeks, **kw),
                       content_type="multipart/form-data", follow_redirects=True)


def delete_remaining(client, post_id):  # noqa: F811
    return client.post(f"/posts/{post_id}/delete-remaining", data={"csrf": client.csrf, "from": "list"},
                       follow_redirects=True).get_data(as_text=True)


def test_ten_weeks_same_weekday_and_time(client, configured):  # noqa: F811
    body = make_series(client, "10").get_data(as_text=True)
    assert "Scheduled 10 weekly posts" in body
    local = [db.parse(p["scheduled_at"]).astimezone() for p in posts()]
    first = datetime.now() + timedelta(days=1)
    assert [d.date() for d in local] == [(first + timedelta(weeks=i)).date() for i in range(10)]
    assert {(d.hour, d.minute) for d in local} == {(9, 0)}
    assert len({p["series_id"] for p in posts()}) == 1 and posts()[0]["series_id"]
    assert len(db.rows("SELECT * FROM deliveries")) == 20


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="can't switch time zone on Windows")
def test_local_time_kept_when_clocks_change(client, configured, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        year = datetime.now().year + 1
        make_series(client, "30", date=f"{year}-01-06")   # winter into summer
        assert {p["scheduled_at"][11:16] for p in posts()} == {"14:00", "13:00"}
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("weeks", ["", "1", "53", "abc", "-2"])
def test_bad_week_count_rejected(client, configured, weeks):  # noqa: F811
    r = make_series(client, weeks)
    assert r.status_code == 400 and "number of weeks" in r.get_data(as_text=True)
    assert posts() == []


def test_post_now_with_repeat_is_refused(client, configured):  # noqa: F811
    r = make_series(client, action="now")
    assert r.status_code == 400 and posts() == []


def test_without_repeat_only_one_post(client, configured):  # noqa: F811
    client.post("/new", data=form(client, repeat_weeks="10"))
    assert len(posts()) == 1 and posts()[0]["series_id"] is None


def test_edit_changes_one_post_and_keeps_shared_image(client, configured):  # noqa: F811
    make_series(client, image=(io.BytesIO(make_image()), "meme.jpg"))
    a, b, c = posts()
    assert a["image_file"] == b["image_file"] == c["image_file"]
    client.post(f"/posts/{b['id']}/edit", data=form(client, text="edited", remove_image="1"))
    assert sorted(p["text"] == "edited" for p in posts()) == [False, False, True]
    assert (db.UPLOAD_DIR / a["image_file"]).exists()


def test_delete_remaining_keeps_sent_and_other_posts(client, configured, sites):  # noqa: F811
    client.post("/new", data=form(client, text="unrelated"))
    make_series(client, image=(io.BytesIO(make_image()), "meme.jpg"))
    first = next(p for p in posts() if p["series_id"])
    db.execute("UPDATE posts SET scheduled_at = ? WHERE id = ?", (db.iso(db.utcnow()), first["id"]))
    scheduler.tick()
    assert len(sites.scheduled) == 3   # the unrelated post and two weeks, held by Mastodon
    assert "Delete remaining (2)" in client.get("/list").get_data(as_text=True)

    assert "Deleted 2 posts" in delete_remaining(client, first["id"])
    assert {p["id"] for p in posts()} >= {first["id"]} and len(posts()) == 2
    assert [b["status"] for b in sites.scheduled.values()] == ["unrelated"]
    assert (db.UPLOAD_DIR / first["image_file"]).exists()   # the sent post still shows it
    assert "Delete remaining" not in client.get("/list").get_data(as_text=True)


def test_delete_remaining_stops_when_a_site_is_down(client, configured, sites):  # noqa: F811
    make_series(client)
    scheduler.tick()
    assert len(sites.scheduled) == 3
    real, n = sites.request, []

    def flaky(method, url, **kw):
        if method == "DELETE":
            n.append(1)
            if len(n) == 2:
                sites.fail_next["scheduled_statuses"] = [503]
        return real(method, url, **kw)
    import requests
    requests.request = flaky   # restored by the sites fixture's monkeypatch
    body = delete_remaining(client, posts()[0]["id"])
    assert "Deleted 1 post from" in body and "still scheduled" in body
    assert len(posts()) == 2 and len(sites.scheduled) == 2   # nothing left behind on Mastodon


def test_delete_remaining_needs_a_series(client, configured):  # noqa: F811
    client.post("/new", data=form(client))
    r = client.post(f"/posts/{posts()[0]['id']}/delete-remaining", data={"csrf": client.csrf})
    assert r.status_code == 404 and len(posts()) == 1


def test_older_database_is_upgraded(data_dir):
    with sqlite3.connect(data_dir / "scheduler.db") as c:
        c.execute("ALTER TABLE posts DROP COLUMN series_id")
        c.execute("INSERT INTO posts (text, scheduled_at, created_at, updated_at) VALUES ('old', 'x', 'x', 'x')")
    db.init()
    db.init()
    assert posts()[0]["text"] == "old" and posts()[0]["series_id"] is None


def test_favicon(client):  # noqa: F811
    assert "favicon.ico" in client.get("/list").get_data(as_text=True)
    assert client.get("/static/favicon.ico").data[:4] == b"\0\0\1\0"
