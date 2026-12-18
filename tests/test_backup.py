import io
import zipfile
from datetime import timedelta

import pytest

from app import backup, db, settings
from conftest import make_image
from test_web import client, form  # noqa: F401


def add_post(when, text="joke", image=None, status="pending"):
    n = db.iso(db.utcnow())
    pid = db.execute("INSERT INTO posts (text, image_file, alt_text, scheduled_at, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?)", (text, image, "", db.iso(when), n, n)).lastrowid
    db.execute("INSERT INTO deliveries (post_id, platform, status) VALUES (?, 'bluesky', ?)", (pid, status))
    return pid


def wipe():
    """Simulate a brand-new PC."""
    db.execute("DELETE FROM posts")
    db.execute("DELETE FROM settings")
    for f in db.UPLOAD_DIR.iterdir():
        f.unlink()


def test_round_trip_with_passwords(configured):
    (db.UPLOAD_DIR / "cat.jpg").write_bytes(make_image())
    add_post(db.utcnow() + timedelta(days=1), "future joke", "cat.jpg")
    add_post(db.utcnow() - timedelta(days=1), "old joke", status="sent")
    data = backup.create_backup("correct horse")

    z = zipfile.ZipFile(io.BytesIO(data))
    assert sorted(z.namelist()) == ["credentials.enc", "manifest.json", "scheduler.db", "uploads/cat.jpg"]
    # Passwords are not readable anywhere in the file.
    assert b"pw" not in z.read("credentials.enc") and b"tok" not in z.read("scheduler.db").split(b"mastodon_token")[-1][:20]

    wipe()
    result = backup.restore_backup(io.BytesIO(data), "correct horse")
    assert result["posts"] == 2 and result["images"] == 1 and result["credentials"]
    assert settings.get("bluesky_app_password") == "pw" and settings.get("mastodon_token") == "tok"
    assert settings.get("bluesky_handle") == "me.bsky.social"
    assert (db.UPLOAD_DIR / "cat.jpg").exists()
    assert result["safety_backup"].exists()


def test_backup_without_passphrase_has_no_secrets(configured):
    data = backup.create_backup(None)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert "credentials.enc" not in z.namelist()
    import sqlite3, tempfile, pathlib
    with tempfile.TemporaryDirectory() as t:
        p = pathlib.Path(t) / "x.db"
        p.write_bytes(z.read("scheduler.db"))
        keys = {r[0] for r in sqlite3.connect(p).execute("SELECT key FROM settings")}
    assert "bluesky_app_password" not in keys and "mastodon_token" not in keys
    assert "bluesky_handle" in keys


def test_wrong_passphrase_changes_nothing(configured):
    add_post(db.utcnow() + timedelta(days=1), "keep me")
    data = backup.create_backup("right passphrase")
    db.execute("UPDATE posts SET text = 'current'")
    with pytest.raises(backup.BackupError, match="doesn't match"):
        backup.restore_backup(io.BytesIO(data), "wrong passphrase")
    assert db.one("SELECT text FROM posts")["text"] == "current"


def test_missing_passphrase_asks_for_it_but_skip_keeps_this_pcs_passwords(configured):
    data = backup.create_backup("right passphrase")
    with pytest.raises(backup.BackupError, match="Enter its passphrase"):
        backup.restore_backup(io.BytesIO(data), "")
    settings.set("bluesky_app_password", "this-pc")
    backup.restore_backup(io.BytesIO(data), "", skip_credentials=True)
    assert settings.get("bluesky_app_password") == "this-pc"


def test_overdue_posts_are_skipped_not_resent(configured):
    add_post(db.utcnow() + timedelta(minutes=30), "soon")
    data = backup.create_backup(None)
    # Pretend the restore happens an hour later: make the post overdue.
    db.execute("DELETE FROM posts")
    z = zipfile.ZipFile(io.BytesIO(data))
    import sqlite3, tempfile, pathlib
    with tempfile.TemporaryDirectory() as t:
        p = pathlib.Path(t) / "x.db"
        p.write_bytes(z.read("scheduler.db"))
        c = sqlite3.connect(p); c.execute("UPDATE posts SET scheduled_at = ?", (db.iso(db.utcnow() - timedelta(hours=1)),)); c.commit(); c.close()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as out:
            out.writestr("manifest.json", z.read("manifest.json"))
            out.write(p, "scheduler.db")
    result = backup.restore_backup(io.BytesIO(buf.getvalue()))
    assert result["overdue"] == 1
    assert db.one("SELECT status FROM deliveries")["status"] == "skipped"


@pytest.mark.parametrize("bad", [b"not a zip", None])
def test_rejects_non_backups_and_unsafe_paths(bad):
    if bad is None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.json", '{"format": "post-scheduler-backup", "version": 1}')
            z.writestr("scheduler.db", b"")
            z.writestr("uploads/../../evil.py", b"x")
        bad = buf.getvalue()
    with pytest.raises(backup.BackupError):
        backup.restore_backup(io.BytesIO(bad))


def test_web_backup_and_restore(client, configured):
    client.post("/new", data=form(client))
    r = client.post("/settings/backup", data={"csrf": client.csrf, "passphrase": "short", "confirm": "short"})
    assert r.status_code == 302  # rejected: too short
    r = client.post("/settings/backup", data={"csrf": client.csrf, "passphrase": "long enough", "confirm": "long enough"})
    assert r.headers["Content-Disposition"].startswith("attachment; filename=post-scheduler-backup-")
    data = r.data
    wipe()
    r = client.post("/settings/restore", data={"csrf": client.csrf, "passphrase": "long enough",
                                               "backup": (io.BytesIO(data), "b.zip")},
                    content_type="multipart/form-data", follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Restored 1 post and 0 images" in html and "passwords were restored" in html
    r = client.post("/settings/restore", data={"csrf": client.csrf, "backup": (io.BytesIO(b"junk"), "b.zip")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "Nothing was changed" in r.get_data(as_text=True)
