"""Background worker: sends posts when they're due."""
from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from . import db, settings
from .platforms import Delivery, PublishError, Threads, get

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 20
MAX_ATTEMPTS = 4
RETRY_DELAYS_MIN = [1, 5, 15]
REMOTE_LEAD = timedelta(minutes=6)   # Mastodon needs scheduled posts 5+ minutes ahead

_wake = threading.Event()
lock = threading.Lock()   # held while checking/sending; a restore takes it to pause sending
last_tick: float | None = None


def poke() -> None:
    """Ask the scheduler to check right away (e.g. after 'Post now')."""
    _wake.set()


def post_dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "text": row["text"],
        "alt_text": row["alt_text"],
        "image_path": (db.UPLOAD_DIR / row["image_file"]) if row["image_file"] else None,
        "scheduled_at": row["scheduled_at"],
        "updated_at": row["updated_at"],
    }


def _delivery(d: dict) -> Delivery:
    def remember(remote_id: str) -> None:
        db.execute("UPDATE deliveries SET remote_id = ? WHERE id = ?", (remote_id, d["id"]))
    return Delivery(d["id"], d["remote_id"], remember)


def _due(sql_where: str, args=()) -> list[tuple[dict, dict]]:
    out = []
    for r in db.rows(
        "SELECT d.id AS d_id, d.*, p.text, p.alt_text, p.image_file, p.scheduled_at, p.updated_at "
        "FROM deliveries d JOIN posts p ON p.id = d.post_id WHERE " + sql_where +
        " ORDER BY p.scheduled_at", args,
    ):
        post = post_dict({**r, "id": r["post_id"]})
        d = {k: r[k] for k in ("platform", "status", "attempts", "remote_id", "remote_tried")}
        d["id"] = r["d_id"]
        out.append((d, post))
    return out


def recover_interrupted() -> None:
    """Handle deliveries left half-done when the app was closed mid-send."""
    for d, _ in _due("d.status = 'sending'"):
        if d["platform"] in ("bluesky", "threads") and d["remote_id"]:
            # Safe to retry: the retry checks whether the post already exists.
            db.execute("UPDATE deliveries SET status = 'pending' WHERE id = ?", (d["id"],))
        else:
            db.execute(
                "UPDATE deliveries SET status = 'failed', error = ? WHERE id = ?",
                ("The app was closed while this was being sent. Check the site; "
                 "if it didn't go out, click Retry.", d["id"]),
            )


def hand_off_remote(now) -> None:
    """Give far-future posts to sites that can schedule them themselves."""
    cutoff = db.iso(now + REMOTE_LEAD)
    for d, post in _due("d.status = 'pending' AND d.remote_tried = 0 AND p.scheduled_at > ?", (cutoff,)):
        platform = get(d["platform"])
        if not platform.supports_remote_schedule or not platform.is_configured():
            continue
        claimed = db.execute(
            "UPDATE deliveries SET remote_tried = 1 WHERE id = ? AND status = 'pending' AND remote_tried = 0",
            (d["id"],),
        ).rowcount
        if not claimed:
            continue
        try:
            remote_id = platform.schedule_remote(post, _delivery(d))
        except Exception as e:
            log.warning("Couldn't hand post %s to %s's scheduler; will post from this PC: %s",
                        post["id"], platform.label, e)
            continue
        updated = db.execute(
            "UPDATE deliveries SET status = 'scheduled_remote', remote_id = ? "
            "WHERE id = ? AND status = 'pending' AND remote_tried = 1",
            (remote_id, d["id"]),
        ).rowcount
        if not updated:
            # The post was edited or deleted while we were talking to the site. Undo.
            try:
                platform.cancel_remote(remote_id)
            except Exception as e:
                log.error("Couldn't cancel outdated scheduled post %s on %s: %s", remote_id, platform.label, e)
        else:
            log.info("Post %s scheduled on %s (id %s)", post["id"], platform.label, remote_id)


def confirm_remote(now) -> None:
    """Mark remotely scheduled posts as sent once the site has published them."""
    cutoff = db.iso(now - timedelta(minutes=1))
    for d, post in _due("d.status = 'scheduled_remote' AND p.scheduled_at <= ?", (cutoff,)):
        platform = get(d["platform"])
        try:
            state = platform.check_remote(d["remote_id"])
        except Exception as e:
            log.info("Couldn't check %s yet: %s", platform.label, e)
            continue
        if state == "published":
            db.execute(
                "UPDATE deliveries SET status = 'sent', sent_at = ?, error = NULL "
                "WHERE id = ? AND status = 'scheduled_remote'",
                (post["scheduled_at"], d["id"]),
            )
            log.info("Post %s published by %s", post["id"], platform.label)


def send_due(now) -> None:
    now_s = db.iso(now)
    late_after = timedelta(minutes=int(settings.get("late_minutes") or 10))
    skip_late = settings.get("late_policy") == "skip"

    for d, post in _due(
        "d.status = 'pending' AND p.scheduled_at <= ? AND (d.next_attempt_at IS NULL OR d.next_attempt_at <= ?)",
        (now_s, now_s),
    ):
        platform = get(d["platform"])
        late = now - db.parse(post["scheduled_at"]) > late_after

        if late and skip_late and d["attempts"] == 0:
            db.execute(
                "UPDATE deliveries SET status = 'skipped', error = ? WHERE id = ? AND status = 'pending'",
                ("Skipped: the PC was off or asleep at the scheduled time.", d["id"]),
            )
            continue

        claimed = db.execute(
            "UPDATE deliveries SET status = 'sending', attempts = attempts + 1, "
            "late = CASE WHEN attempts = 0 THEN ? ELSE late END "
            "WHERE id = ? AND status = 'pending'",
            (int(late), d["id"]),
        ).rowcount
        if not claimed:
            continue
        attempts = d["attempts"] + 1

        if not platform.is_configured():
            db.execute(
                "UPDATE deliveries SET status = 'failed', error = ? WHERE id = ?",
                (f"{platform.label} isn't set up yet. Add your login in Settings, then click Retry.", d["id"]),
            )
            continue

        try:
            remote_id, url = platform.publish(post, _delivery(d))
        except PublishError as e:
            _record_failure(d["id"], str(e), e.retryable, attempts, now)
            continue
        except Exception as e:
            log.exception("Unexpected error posting to %s", platform.label)
            _record_failure(d["id"], f"{platform.label}: {e}", True, attempts, now)
            continue

        db.execute(
            "UPDATE deliveries SET status = 'sent', remote_id = ?, url = ?, sent_at = ?, "
            "error = NULL, next_attempt_at = NULL WHERE id = ?",
            (remote_id, url, db.iso(db.utcnow()), d["id"]),
        )
        log.info("Post %s sent to %s: %s", post["id"], platform.label, url)


def _record_failure(delivery_id: int, error: str, retryable: bool, attempts: int, now) -> None:
    if retryable and attempts < MAX_ATTEMPTS:
        delay = RETRY_DELAYS_MIN[min(attempts - 1, len(RETRY_DELAYS_MIN) - 1)]
        db.execute(
            "UPDATE deliveries SET status = 'pending', error = ?, next_attempt_at = ? WHERE id = ?",
            (error, db.iso(now + timedelta(minutes=delay)), delivery_id),
        )
        log.warning("Attempt %s failed, retrying in %s min: %s", attempts, delay, error)
    else:
        db.execute("UPDATE deliveries SET status = 'failed', error = ? WHERE id = ?", (error, delivery_id))
        log.error("Giving up: %s", error)


def keep_logins_fresh(now) -> None:
    """Renew logins that expire unless renewed (Threads' 60-day token)."""
    Threads().keep_fresh(now)


def tick(now=None) -> None:
    global last_tick
    now = now or db.utcnow()
    with lock:
        for step in (keep_logins_fresh, hand_off_remote, confirm_remote, send_due):
            try:
                step(now)
            except Exception:
                log.exception("Scheduler step %s failed", step.__name__)
    last_tick = time.time()


class Scheduler(threading.Thread):
    def __init__(self):
        super().__init__(name="scheduler", daemon=True)

    def run(self) -> None:
        recover_interrupted()
        log.info("Scheduler started")
        while True:
            tick()
            _wake.wait(INTERVAL_SECONDS)
            _wake.clear()
