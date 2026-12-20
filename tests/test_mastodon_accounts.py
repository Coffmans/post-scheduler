"""Several Mastodon accounts (e.g. Fosstodon and me.dm) side by side."""
import io
from datetime import timedelta

import pytest

from app import backup, db, platforms, scheduler, settings
from app.platforms.mastodon import label_for
from test_scheduler import add_post, status
from test_web import client, form  # noqa: F401


@pytest.fixture
def two_accounts(configured):
    settings.set_mastodon_extra_ids([2])
    settings.set("mastodon2_instance", "me.dm")
    settings.set("mastodon2_token", "tok2")


def settings_form(client, **kw):
    data = {"csrf": client.csrf, "mastodon_instance": "https://fosstodon.org", "bluesky_handle": "me.bsky.social",
            "bluesky_service": "https://bsky.social", "late_policy": "send", "late_minutes": "10", "port": "8080"}
    data.update(kw)
    return {k: v for k, v in data.items() if v is not None}


def test_labels():
    assert label_for("https://fosstodon.org") == "Fosstodon"
    assert label_for("https://me.dm") == "me.dm"
    assert label_for("") == "Mastodon"


def test_registry_lists_every_account(two_accounts):
    assert platforms.keys() == ["mastodon", "mastodon2", "bluesky", "tumblr", "threads"]
    m2 = platforms.get("mastodon2")
    assert m2.base == "https://me.dm" and m2.label == "me.dm" and m2.is_configured()
    assert platforms.known("mastodon7") and not platforms.known("mastodon1") and not platforms.known("x")


def test_post_goes_to_each_account_with_its_own_token(sites, two_accounts):
    pid = add_post(db.utcnow(), platforms=("mastodon", "mastodon2"))
    scheduler.tick()
    s = status(pid)
    assert s["mastodon"]["status"] == "sent" and s["mastodon2"]["status"] == "sent"
    posts = [(url, kw["headers"]["Authorization"]) for m, url, kw in sites.calls if url.endswith("/api/v1/statuses")]
    assert sorted(posts) == [("https://fosstodon.org/api/v1/statuses", "Bearer tok"),
                             ("https://me.dm/api/v1/statuses", "Bearer tok2")]


def test_far_future_post_held_by_both_servers(sites, two_accounts):
    pid = add_post(db.utcnow() + timedelta(hours=2), platforms=("mastodon", "mastodon2"))
    scheduler.tick()
    assert {d["status"] for d in status(pid).values()} == {"scheduled_remote"}
    assert len(sites.scheduled) == 2


def test_add_account_and_read_its_limit(client, sites, configured):
    r = client.post("/settings", data=settings_form(client, add_mastodon="1"))
    assert r.headers["Location"].endswith("#mastodon2")
    assert settings.mastodon_extra_ids() == [2]
    r = client.post("/settings/test/mastodon2", data=settings_form(
        client, mastodon2_instance="me.dm", mastodon2_token="tok2"), follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "me.dm: connected as @tester" in body and "1,000 characters" in body
    assert platforms.get("mastodon2").char_limit == 1000
    page = client.get("/new").get_data(as_text=True)
    assert 'name="platform_mastodon2"' in page and 'data-limit="1000"' in page


def test_each_account_has_its_own_limit(client, two_accounts):
    settings.set("mastodon2_char_limit", "1000")
    text = "y" * 700
    r = client.post("/new", data=form(client, text=text, platform_bluesky=None, platform_mastodon2="1"))
    assert "Too long for Fosstodon: 700 of 500" in r.get_data(as_text=True)
    r = client.post("/new", data=form(client, text=text, platform_bluesky=None, platform_mastodon=None,
                                      platform_mastodon2="1"), follow_redirects=True)
    assert "Scheduled for" in r.get_data(as_text=True)
    assert [d["platform"] for d in db.rows("SELECT * FROM deliveries")] == ["mastodon2"]


def test_changing_server_reads_new_limit(client, sites, configured):
    client.post("/settings", data=settings_form(client, mastodon_instance="fosstodon.org/"))
    assert not [c for c in sites.calls if "instance" in c[1]]  # same server: nothing to read
    client.post("/settings", data=settings_form(client, mastodon_instance="me.dm"))
    assert platforms.get("mastodon").char_limit == 1000


def test_remove_account_blocked_while_posts_are_scheduled(client, two_accounts):
    pid = add_post(db.utcnow() + timedelta(days=1), platforms=("mastodon2",))
    r = client.post("/settings", data=settings_form(client, remove_mastodon2="1"), follow_redirects=True)
    assert "still has 1 scheduled post" in r.get_data(as_text=True)
    assert settings.mastodon_extra_ids() == [2]

    db.execute("UPDATE deliveries SET status = 'sent' WHERE post_id = ?", (pid,))
    client.post("/settings", data=settings_form(client, remove_mastodon2="1"))
    assert settings.mastodon_extra_ids() == [] and settings.get("mastodon2_token") == ""
    # The old post still shows, and a new account gets a fresh number.
    assert client.get("/list").status_code == 200
    client.post("/settings", data=settings_form(client, add_mastodon="1"))
    assert settings.mastodon_extra_ids() == [3]


def test_backup_keeps_every_token(two_accounts):
    data = backup.create_backup("correct horse")
    db.execute("DELETE FROM settings")
    settings.set("mastodon2_token", "")
    backup.restore_backup(io.BytesIO(data), "correct horse")
    assert settings.mastodon_extra_ids() == [2]
    assert settings.get("mastodon2_token") == "tok2" and settings.get("mastodon_token") == "tok"
    assert settings.get("mastodon2_instance") == "me.dm"


def test_backup_without_passphrase_has_no_extra_tokens(two_accounts):
    import sqlite3, tempfile, pathlib, zipfile
    z = zipfile.ZipFile(io.BytesIO(backup.create_backup(None)))
    with tempfile.TemporaryDirectory() as t:
        p = pathlib.Path(t) / "x.db"
        p.write_bytes(z.read("scheduler.db"))
        keys = {r[0] for r in sqlite3.connect(p).execute("SELECT key FROM settings")}
    assert "mastodon2_token" not in keys and "mastodon2_instance" in keys
