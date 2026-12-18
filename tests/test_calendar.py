from datetime import datetime, timedelta, timezone

import pytest

from app import db, scheduler
from test_web import client, form  # noqa: F401  (fixtures/helpers)


def week_range():
    now = datetime.now(timezone.utc)
    return {"start": (now - timedelta(days=3)).isoformat(), "end": (now + timedelta(days=4)).isoformat()}


def test_events_feed(client, configured):
    client.post("/new", data=form(client))
    events = client.get("/api/events", query_string=week_range()).get_json()
    assert len(events) == 1
    ev = events[0]
    assert ev["title"].startswith("Why did the scarecrow")
    assert ev["startEditable"] is True and "ev-scheduled" in ev["classNames"]
    assert "from=calendar" in ev["extendedProps"]["editUrl"]
    # Outside the range: nothing.
    far = {"start": "2030-01-01T00:00:00Z", "end": "2030-01-08T00:00:00Z"}
    assert client.get("/api/events", query_string=far).get_json() == []


def test_slot_click_prefills_form(client):
    html = client.get("/new?date=2027-03-04&time=14:30&from=calendar").get_data(as_text=True)
    assert 'value="2027-03-04"' in html and 'value="14:30"' in html
    assert 'name="from" value="calendar"' in html


def test_save_from_calendar_returns_to_calendar_week(client, configured):
    r = client.post("/new", data=form(client, **{"from": "calendar"}))
    assert "/calendar?date=" in r.headers["Location"]


def move(client, pid, when, csrf=True):
    headers = {"X-CSRF-Token": client.csrf} if csrf else {}
    return client.post(f"/api/posts/{pid}/move", json={"start": when.isoformat()}, headers=headers)


def test_drag_to_new_time(client, configured, sites):
    client.post("/new", data=form(client))
    scheduler.tick()
    assert len(sites.scheduled) == 1  # Fosstodon is holding the original
    pid = db.one("SELECT id FROM posts")["id"]
    new_time = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)
    r = move(client, pid, new_time)
    assert r.get_json()["ok"] is True
    assert db.one("SELECT scheduled_at FROM posts")["scheduled_at"] == db.iso(new_time)
    assert sites.scheduled == {}  # old Fosstodon copy pulled back
    scheduler.tick()
    assert [b["scheduled_at"] for b in sites.scheduled.values()] == [db.iso(new_time)]


def test_drag_into_past_or_without_csrf_rejected(client, configured):
    client.post("/new", data=form(client))
    pid = db.one("SELECT id FROM posts")["id"]
    r = move(client, pid, datetime.now(timezone.utc) - timedelta(hours=1))
    assert r.status_code == 400 and "future" in r.get_json()["error"]
    assert move(client, pid, datetime.now(timezone.utc) + timedelta(days=1), csrf=False).status_code == 400


def test_sent_post_cannot_be_moved(client, configured, sites):
    client.post("/new", data=form(client, action="now", date="", time=""))
    scheduler.tick()
    pid = db.one("SELECT id FROM posts")["id"]
    ev = client.get("/api/events", query_string=week_range()).get_json()[0]
    assert ev["startEditable"] is False and "ev-sent" in ev["classNames"]
    r = move(client, pid, datetime.now(timezone.utc) + timedelta(days=1))
    assert r.status_code == 409


def test_list_edit_returns_to_list(client, configured):
    client.post("/new", data=form(client))
    assert client.post("/new", data=form(client)).headers["Location"].startswith("/calendar?date=")
    html = client.get("/list").get_data(as_text=True)
    assert "from=list" in html


def test_calendar_is_home_page(client):
    html = client.get("/").get_data(as_text=True)
    assert "fullcalendar/index.global.min.js" in html and 'id="calendar"' in html
