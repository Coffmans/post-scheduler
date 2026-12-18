from datetime import timedelta

from app import db, scheduler, settings


def add_post(when, platforms=("mastodon", "bluesky"), text="hello #jokes"):
    now = db.iso(db.utcnow())
    pid = db.execute("INSERT INTO posts (text, alt_text, scheduled_at, created_at, updated_at) VALUES (?,?,?,?,?)",
                     (text, "", db.iso(when), now, now)).lastrowid
    for p in platforms:
        db.execute("INSERT INTO deliveries (post_id, platform) VALUES (?, ?)", (pid, p))
    return pid


def status(pid):
    return {d["platform"]: d for d in db.rows("SELECT * FROM deliveries WHERE post_id = ?", (pid,))}


def test_due_post_goes_to_both_sites(sites, configured):
    pid = add_post(db.utcnow() - timedelta(seconds=5))
    scheduler.tick()
    s = status(pid)
    assert s["mastodon"]["status"] == "sent" and s["bluesky"]["status"] == "sent"
    assert len(sites.statuses) == 1 and len(sites.bsky_records) == 1
    rec = next(iter(sites.bsky_records.values()))
    assert rec["facets"][0]["features"][0]["tag"] == "jokes"
    scheduler.tick()  # nothing posts twice
    assert len(sites.statuses) == 1 and len(sites.bsky_records) == 1


def test_future_post_not_sent_but_handed_to_fosstodon(sites, configured):
    pid = add_post(db.utcnow() + timedelta(hours=2))
    scheduler.tick()
    s = status(pid)
    assert s["mastodon"]["status"] == "scheduled_remote"
    assert s["bluesky"]["status"] == "pending"
    assert not sites.statuses and not sites.bsky_records and len(sites.scheduled) == 1
    # Two hours later Fosstodon has published it (removed from its queue).
    sites.scheduled.clear()
    scheduler.tick(db.utcnow() + timedelta(hours=2, minutes=2))
    s = status(pid)
    assert s["mastodon"]["status"] == "sent" and s["bluesky"]["status"] == "sent"


def test_temporary_failure_retries_then_succeeds(sites, configured):
    pid = add_post(db.utcnow(), platforms=("bluesky",))
    sites.fail_next["createRecord"] = [503]
    scheduler.tick()
    d = status(pid)["bluesky"]
    assert d["status"] == "pending" and d["attempts"] == 1 and "boom" in d["error"]
    scheduler.tick()  # too soon: waits for the retry time
    assert status(pid)["bluesky"]["attempts"] == 1
    scheduler.tick(db.utcnow() + timedelta(minutes=2))
    d = status(pid)["bluesky"]
    assert d["status"] == "sent" and len(sites.bsky_records) == 1


def test_bluesky_retry_after_lost_response_does_not_double_post(sites, configured):
    pid = add_post(db.utcnow(), platforms=("bluesky",))
    scheduler.tick()
    rkey = status(pid)["bluesky"]["remote_id"]
    # Pretend we never heard back: reset to pending and run again.
    db.execute("UPDATE deliveries SET status='pending' WHERE post_id=?", (pid,))
    scheduler.tick()
    assert len(sites.bsky_records) == 1 and status(pid)["bluesky"]["remote_id"] == rkey


def test_bad_login_fails_without_retry(sites, configured):
    pid = add_post(db.utcnow(), platforms=("mastodon",))
    sites.fail_next["/api/v1/statuses"] = [401]
    scheduler.tick()
    d = status(pid)["mastodon"]
    assert d["status"] == "failed" and "Check Settings" in d["error"]


def test_late_posts_skipped_when_setting_says_so(sites, configured):
    settings.set("late_policy", "skip")
    pid = add_post(db.utcnow() - timedelta(hours=3))
    scheduler.tick()
    assert {d["status"] for d in status(pid).values()} == {"skipped"}
    assert not sites.statuses


def test_late_posts_sent_and_flagged_by_default(sites, configured):
    pid = add_post(db.utcnow() - timedelta(hours=3), platforms=("bluesky",))
    scheduler.tick()
    d = status(pid)["bluesky"]
    assert d["status"] == "sent" and d["late"] == 1


def test_not_configured_fails_with_helpful_message(sites):
    pid = add_post(db.utcnow(), platforms=("bluesky",))
    scheduler.tick()
    d = status(pid)["bluesky"]
    assert d["status"] == "failed" and "Settings" in d["error"]


def test_interrupted_send_recovery():
    pid = add_post(db.utcnow())
    db.execute("UPDATE deliveries SET status='sending'")
    db.execute("UPDATE deliveries SET remote_id='abc' WHERE platform='bluesky'")
    scheduler.recover_interrupted()
    s = status(pid)
    assert s["bluesky"]["status"] == "pending"
    assert s["mastodon"]["status"] == "failed"


def test_image_post(sites, configured, data_dir):
    from conftest import make_image
    (db.UPLOAD_DIR / "x.jpg").write_bytes(make_image(size=(3000, 2000), noise=True))
    pid = add_post(db.utcnow())
    db.execute("UPDATE posts SET image_file='x.jpg', alt_text='a cat' WHERE id=?", (pid,))
    scheduler.tick()
    assert sites.statuses[0]["media_ids"]
    rec = next(iter(sites.bsky_records.values()))
    img = rec["embed"]["images"][0]
    assert img["alt"] == "a cat" and img["aspectRatio"]["width"] <= 2000
