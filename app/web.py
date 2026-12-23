"""The web pages."""
from __future__ import annotations

import io
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

from flask import (Blueprint, abort, flash, jsonify, redirect, render_template, request,
                   send_file, send_from_directory, session, url_for)

from . import backup, db, imagehost, images, scheduler, settings
from . import platforms as sites
from .platforms import PublishError, all_platforms, get, known
from .platforms.threads import Threads
from .platforms.tumblr import Tumblr

bp = Blueprint("web", __name__)

ACTIVE = ("pending", "scheduled_remote", "sending")
MAX_REPEAT_WEEKS = 52
# Posts of a weekly series that haven't gone out anywhere yet.
SERIES_WAITING = ("series_id = ? AND scheduled_at > ? AND NOT EXISTS (SELECT 1 FROM deliveries d "
                  "WHERE d.post_id = posts.id AND d.status IN ('sent','sending'))")


# ---- helpers ----------------------------------------------------------------

@bp.before_app_request
def csrf_protect():
    if request.method == "POST":
        token = session.get("csrf")
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf")
        if not token or sent != token:
            abort(400, "This form expired. Go back, reload the page and try again.")


@bp.app_context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    age = None if scheduler.last_tick is None else int(time.time() - scheduler.last_tick)
    return {"csrf_token": session["csrf"], "platforms": all_platforms(),
            "scheduler_age": age, "tz_name": datetime.now().astimezone().tzname()}


def local(iso_s: str) -> datetime:
    return db.parse(iso_s).astimezone()


@bp.app_template_filter("when")
def fmt_when(iso_s: str) -> str:
    dt = local(iso_s)
    hour = dt.hour % 12 or 12
    return f"{dt:%a, %b} {dt.day}, {dt.year} · {hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def load_posts(where: str, args=(), order="ASC", limit=500) -> list[dict]:
    posts = db.rows(f"SELECT * FROM posts WHERE {where} ORDER BY scheduled_at {order} LIMIT {int(limit)}", args)
    if not posts:
        return []
    ids = [p["id"] for p in posts]
    qs = ",".join("?" * len(ids))
    deliveries = db.rows(f"SELECT * FROM deliveries WHERE post_id IN ({qs}) ORDER BY platform DESC", ids)
    for p in posts:
        p["deliveries"] = [d for d in deliveries if d["post_id"] == p["id"]]
        for d in p["deliveries"]:
            d["label"] = get(d["platform"]).label if known(d["platform"]) else d["platform"]
        p["editable"], p["why_locked"] = editability(p)
    now_s = db.iso(db.utcnow())
    waiting = {s: db.one(f"SELECT COUNT(*) AS n FROM posts WHERE {SERIES_WAITING}", (s, now_s))["n"]
               for s in {p["series_id"] for p in posts if p["series_id"]}}
    for p in posts:
        p["series_waiting"] = waiting.get(p["series_id"], 0)
    return posts


def editability(post: dict) -> tuple[bool, str]:
    statuses = {d["status"] for d in post["deliveries"]}
    if statuses & {"sent", "sending"}:
        return False, "This post has already gone out to at least one site."
    due = db.parse(post["scheduled_at"]) <= db.utcnow()
    if due and "scheduled_remote" in statuses:
        return False, "The site is publishing this post right now. Try again in a minute."
    return True, ""


def cancel_remote(d: dict) -> str | None:
    """Pull a post back from a site's own scheduler. Returns an error message or None."""
    if d["status"] != "scheduled_remote":
        return None
    platform = get(d["platform"])
    try:
        platform.cancel_remote(d["remote_id"])
    except PublishError as e:
        return f"Couldn't reach {platform.label} to change its scheduled copy of this post ({e}). Try again in a moment."
    db.execute("UPDATE deliveries SET status = 'pending', remote_id = NULL WHERE id = ?", (d["id"],))
    d["status"], d["remote_id"] = "pending", None
    return None


def default_when() -> datetime:
    nxt = (datetime.now() + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    return nxt


# ---- pages ------------------------------------------------------------------

@bp.route("/list")
def index():
    active_ids = "SELECT post_id FROM deliveries WHERE status IN ('pending','scheduled_remote','sending')"
    upcoming = load_posts(f"id IN ({active_ids})")
    history = load_posts(f"id NOT IN ({active_ids})", order="DESC", limit=100)
    unconfigured = [p.label for p in all_platforms() if not p.is_configured()]
    return render_template("index.html", upcoming=upcoming, history=history, unconfigured=unconfigured)


@bp.route("/new", methods=["GET", "POST"])
def new_post():
    if request.method == "POST":
        return save_post(None)
    when = default_when()
    date_s, time_s = when.strftime("%Y-%m-%d"), when.strftime("%H:%M")
    try:  # a slot clicked on the calendar
        picked = datetime.strptime(f"{request.args['date']} {request.args['time']}", "%Y-%m-%d %H:%M")
        date_s, time_s = picked.strftime("%Y-%m-%d"), picked.strftime("%H:%M")
    except (KeyError, ValueError):
        pass
    form = {"date": date_s, "time": time_s, "text": "", "alt_text": "",
            "chosen": [p.key for p in all_platforms() if p.is_configured()] or sites.keys()}
    return render_template("edit.html", post=None, form=form, errors=[],
                           back=request.args.get("from"))


@bp.route("/posts/<int:post_id>/edit", methods=["GET", "POST"])
def edit_post(post_id: int):
    posts = load_posts("id = ?", (post_id,))
    if not posts:
        abort(404)
    post = posts[0]
    if not post["editable"]:
        flash(post["why_locked"], "error")
        return redirect(url_for("web.index"))
    if request.method == "POST":
        return save_post(post)
    when = local(post["scheduled_at"])
    form = {"date": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M"), "text": post["text"],
            "alt_text": post["alt_text"], "chosen": [d["platform"] for d in post["deliveries"]]}
    return render_template("edit.html", post=post, form=form, errors=[], back=request.args.get("from"))


@bp.route("/posts/<int:post_id>/copy")
def copy_post(post_id: int):
    """Start a new post from an old one (handy for reposting a favorite)."""
    post = db.one("SELECT * FROM posts WHERE id = ?", (post_id,))
    if not post:
        abort(404)
    when = default_when()
    chosen = [d["platform"] for d in db.rows("SELECT platform FROM deliveries WHERE post_id = ?", (post_id,))]
    form = {"date": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M"), "text": post["text"],
            "alt_text": post["alt_text"], "chosen": chosen, "copy_image": post["image_file"]}
    return render_template("edit.html", post=None, form=form, errors=[], back=request.args.get("from"))


def save_post(existing: dict | None):
    f = request.form
    now_mode = f.get("action") == "now"
    text = f.get("text", "").replace("\r\n", "\n").strip()
    alt = f.get("alt_text", "").strip()
    chosen = [k for k in sites.keys() if f.get(f"platform_{k}")]
    errors: list[str] = []

    # When
    when = None
    if now_mode:
        when = db.utcnow()
    else:
        try:
            naive = datetime.strptime(f"{f.get('date', '')} {f.get('time', '')}", "%Y-%m-%d %H:%M")
            when = naive.astimezone().astimezone(timezone.utc)
            if when < db.utcnow() - timedelta(minutes=1):
                errors.append("That date and time has already passed. Pick a later time, or use Post now.")
        except ValueError:
            errors.append("Please pick a date and a time.")

    # Repeat (new posts only): the same local time each week, also when the clocks change
    repeat = bool(f.get("repeat")) and not existing
    times = [when]
    if repeat and now_mode:
        errors.append("Repeat weekly starts at the date and time you picked. Click Schedule post, "
                      "or untick Repeat weekly to post now.")
    elif repeat:
        weeks = f.get("repeat_weeks", "").strip()
        if not (weeks.isascii() and weeks.isdigit() and 2 <= int(weeks) <= MAX_REPEAT_WEEKS):
            errors.append(f"Repeat weekly: enter a number of weeks from 2 to {MAX_REPEAT_WEEKS}.")
        elif when:
            times = [(naive + timedelta(weeks=i)).astimezone().astimezone(timezone.utc) for i in range(int(weeks))]

    # Image
    new_image = None
    upload = request.files.get("image")
    if upload and upload.filename:
        data = upload.read()
        try:
            new_image = (data, images.validate(data))
        except ValueError as e:
            errors.append(str(e))
    copy_image = f.get("copy_image") or None
    if copy_image and not (db.UPLOAD_DIR / copy_image).is_file():
        copy_image = None
    keep_old = existing and existing["image_file"] and not f.get("remove_image")
    has_image = bool(new_image or keep_old or copy_image)

    # Content
    if not text and not has_image:
        errors.append("Write something or add an image.")
    if not chosen:
        errors.append("Choose at least one site to post to.")
    for key in chosen:
        p = get(key)
        n = p.count(text)
        if n > p.char_limit:
            errors.append(f"Too long for {p.label}: {n} of {p.char_limit} characters.")
    if len(alt) > 1500:
        errors.append("Image description is too long (1,500 characters max).")

    if errors:
        form = {"date": f.get("date", ""), "time": f.get("time", ""), "text": text, "alt_text": alt,
                "chosen": chosen, "copy_image": copy_image,
                "repeat": repeat, "repeat_weeks": f.get("repeat_weeks", "")}
        return render_template("edit.html", post=existing, form=form, errors=errors,
                               back=request.form.get("from")), 400

    # Pull back any copy a site is holding for us before changing anything.
    if existing:
        for d in existing["deliveries"]:
            err = cancel_remote(d)
            if err:
                flash(err, "error")
                return redirect(url_for("web.index"))

    image_file = existing["image_file"] if keep_old else None
    if new_image:
        data, ext = new_image
        image_file = uuid.uuid4().hex + ext
        (db.UPLOAD_DIR / image_file).write_bytes(data)
    elif copy_image and not existing:
        image_file = copy_image  # shared with the original post
    old_image = existing["image_file"] if existing else None

    now_s, when_s = db.iso(db.utcnow()), db.iso(when)
    with db.conn() as c:
        c.execute("BEGIN")
        if existing:
            post_id = existing["id"]
            post_ids = [post_id]
            c.execute("UPDATE posts SET text=?, image_file=?, alt_text=?, scheduled_at=?, updated_at=? WHERE id=?",
                      (text, image_file, alt, when_s, now_s, post_id))
            c.execute(f"DELETE FROM deliveries WHERE post_id = ? AND platform NOT IN ({','.join('?' * len(chosen))})",
                      (post_id, *chosen))
        else:
            series_id = uuid.uuid4().hex if repeat else None
            post_ids = [c.execute(
                "INSERT INTO posts (text, image_file, alt_text, scheduled_at, created_at, updated_at, series_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (text, image_file, alt, db.iso(t), now_s, now_s, series_id)).lastrowid
                for t in times]
        for post_id in post_ids:
            for key in chosen:
                c.execute(
                    "INSERT INTO deliveries (post_id, platform) VALUES (?, ?) "
                    "ON CONFLICT(post_id, platform) DO UPDATE SET status='pending', attempts=0, next_attempt_at=NULL, "
                    "remote_id=NULL, remote_tried=0, url=NULL, error=NULL, sent_at=NULL, late=0",
                    (post_id, key))
        c.execute("COMMIT")

    if old_image and old_image != image_file:
        remove_image_if_unused(old_image)

    missing = [get(k).label for k in chosen if not get(k).is_configured()]
    if image_file and "threads" in chosen and not imagehost.is_configured():
        missing.append("ImgBB (needed for images on Threads)")
    if missing:
        flash(f"Saved, but {' and '.join(missing)} {'isn' if len(missing) == 1 else 'aren'}'t set up yet. Add your login in Settings before the post time.", "warn")
    elif now_mode:
        flash("Posting now. Refresh in a few seconds to see the result.", "ok")
    elif repeat:
        flash(f"Scheduled {len(times)} weekly posts, from {fmt_when(when_s)} to {fmt_when(db.iso(times[-1]))}.", "ok")
    else:
        flash(f"Scheduled for {fmt_when(when_s)}.", "ok")
    scheduler.poke()
    return redirect(back_url())


def back_url() -> str:
    """Go back to the List if that's where the user came from; otherwise to the
    calendar, on the week of the post."""
    if (request.form.get("from") or request.args.get("from")) == "list":
        return url_for("web.index")
    date_s = request.form.get("date") or request.args.get("date") or ""
    return url_for("web.calendar", date=date_s) if date_s else url_for("web.calendar")


def remove_image_if_unused(name: str) -> None:
    if not db.one("SELECT id FROM posts WHERE image_file = ?", (name,)):
        (db.UPLOAD_DIR / name).unlink(missing_ok=True)


@bp.post("/posts/<int:post_id>/delete")
def delete_post(post_id: int):
    posts = load_posts("id = ?", (post_id,))
    if not posts:
        abort(404)
    post = posts[0]
    if any(d["status"] == "sending" for d in post["deliveries"]):
        flash("This post is being sent right now. Try again in a moment.", "error")
        return redirect(back_url())
    for d in post["deliveries"]:
        if d["status"] == "scheduled_remote" and db.parse(post["scheduled_at"]) > db.utcnow():
            err = cancel_remote(d)
            if err:
                flash(err, "error")
                return redirect(back_url())
    db.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    if post["image_file"]:
        remove_image_if_unused(post["image_file"])
    sent = any(d["status"] == "sent" for d in post["deliveries"])
    flash(f"Deleted the post for {fmt_when(post['scheduled_at'])}."
          + (" Copies already published stay on the sites." if sent else ""), "ok")
    return redirect(back_url())


def delete_if_waiting(post_id: int) -> tuple[bool, str | None]:
    """Delete one post of a series unless it has gone out. Returns (deleted, error message)."""
    for _ in range(3):
        posts = load_posts("id = ?", (post_id,))   # fresh: the scheduler may have just handed it to a site
        if not posts or not posts[0]["editable"] or db.parse(posts[0]["scheduled_at"]) <= db.utcnow():
            return False, None
        for d in posts[0]["deliveries"]:
            err = cancel_remote(d)
            if err:
                return False, err
        gone = db.execute("DELETE FROM posts WHERE id = ? AND NOT EXISTS (SELECT 1 FROM deliveries d "
                          "WHERE d.post_id = posts.id AND d.status IN ('scheduled_remote','sending','sent'))",
                          (post_id,)).rowcount
        if gone:
            if posts[0]["image_file"]:
                remove_image_if_unused(posts[0]["image_file"])
            return True, None
    return False, "A post was being handed to a site just now. Try again in a moment."


@bp.post("/posts/<int:post_id>/delete-remaining")
def delete_remaining(post_id: int):
    """Delete every post of this post's weekly series that hasn't gone out yet."""
    post = db.one("SELECT series_id FROM posts WHERE id = ?", (post_id,))
    if not post or not post["series_id"]:
        abort(404)
    deleted, err = 0, None
    for r in db.rows(f"SELECT id FROM posts WHERE {SERIES_WAITING} ORDER BY scheduled_at",
                     (post["series_id"], db.iso(db.utcnow()))):
        gone, err = delete_if_waiting(r["id"])
        deleted += gone
        if err:
            break
    done = f"Deleted {deleted} post{'' if deleted == 1 else 's'} from the weekly series."
    if err:
        flash((f"{done} The rest are still scheduled. " if deleted else "") + err, "error")
    else:
        flash(f"{done} Any already published stay on the sites.", "ok")
    return redirect(back_url())


@bp.post("/posts/<int:post_id>/now")
def post_now(post_id: int):
    posts = load_posts("id = ?", (post_id,))
    if not posts:
        abort(404)
    post = posts[0]
    if not post["editable"]:
        flash(post["why_locked"], "error")
        return redirect(url_for("web.index"))
    for d in post["deliveries"]:
        err = cancel_remote(d)
        if err:
            flash(err, "error")
            return redirect(url_for("web.index"))
    now_s = db.iso(db.utcnow())
    with db.conn() as c:
        c.execute("BEGIN")
        c.execute("UPDATE posts SET scheduled_at = ?, updated_at = ? WHERE id = ?", (now_s, now_s, post_id))
        c.execute("UPDATE deliveries SET status='pending', attempts=0, next_attempt_at=NULL, error=NULL, "
                  "remote_tried=1 WHERE post_id = ? AND status NOT IN ('sent','sending')", (post_id,))
        c.execute("COMMIT")
    scheduler.poke()
    flash("Posting now. Refresh in a few seconds to see the result.", "ok")
    return redirect(url_for("web.index"))


@bp.post("/deliveries/<int:delivery_id>/retry")
def retry(delivery_id: int):
    n = db.execute("UPDATE deliveries SET status='pending', attempts=0, next_attempt_at=NULL, error=NULL, "
                   "remote_tried=1 WHERE id = ? AND status IN ('failed','skipped')", (delivery_id,)).rowcount
    if n:
        scheduler.poke()
        flash("Trying again now. Refresh in a few seconds.", "ok")
    return redirect(url_for("web.index"))


# ---- calendar ---------------------------------------------------------------

@bp.route("/")
@bp.route("/calendar")
def calendar():
    return render_template("calendar.html", initial_date=request.args.get("date", ""),
                           unconfigured=[p.label for p in all_platforms() if not p.is_configured()])


def overall_status(deliveries: list[dict]) -> str:
    st = {d["status"] for d in deliveries}
    if "failed" in st:
        return "failed"
    if st & {"pending", "scheduled_remote", "sending"}:
        return "scheduled"
    if "skipped" in st:
        return "skipped"
    return "sent"


@bp.route("/api/events")
def api_events():
    """Posts between two dates, in the format the calendar expects."""
    def to_utc(arg: str) -> str:
        try:
            return db.iso(datetime.fromisoformat(request.args[arg].replace("Z", "+00:00")))
        except (KeyError, ValueError):
            abort(400)
    posts = load_posts("scheduled_at >= ? AND scheduled_at < ?", (to_utc("start"), to_utc("end")))
    now = db.utcnow()
    events = []
    for p in posts:
        start = db.parse(p["scheduled_at"])
        status = overall_status(p["deliveries"])
        movable = p["editable"] and start > now and status == "scheduled"
        events.append({
            "id": str(p["id"]),
            "start": db.iso(start),
            "end": db.iso(start + timedelta(minutes=30)),
            "title": p["text"] or "(image only)",
            "classNames": [f"ev-{status}"],
            "startEditable": movable,
            "extendedProps": {
                "status": status,
                "image": url_for("web.upload", name=p["image_file"]) if p["image_file"] else None,
                "sites": ", ".join(f'{d["label"]}: {d["status"].replace("_remote", "").replace("_", " ")}'
                                   for d in p["deliveries"]),
                "editable": p["editable"],
                "repeats": bool(p["series_id"]),
                "editUrl": url_for("web.edit_post", post_id=p["id"], **{"from": "calendar"}),
                "listUrl": url_for("web.index") + f"#post-{p['id']}",
            },
        })
    return jsonify(events)


@bp.post("/api/posts/<int:post_id>/move")
def api_move(post_id: int):
    """Drag-and-drop on the calendar: give a post a new time."""
    data = request.get_json(silent=True) or {}
    try:
        when = datetime.fromisoformat(str(data["start"]).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (KeyError, ValueError):
        return jsonify(ok=False, error="That time wasn't understood."), 400
    posts = load_posts("id = ?", (post_id,))
    if not posts:
        return jsonify(ok=False, error="That post no longer exists."), 404
    post = posts[0]
    if not post["editable"]:
        return jsonify(ok=False, error=post["why_locked"]), 409
    if when < db.utcnow() + timedelta(minutes=1):
        return jsonify(ok=False, error="Pick a time in the future."), 400
    for d in post["deliveries"]:
        err = cancel_remote(d)
        if err:
            return jsonify(ok=False, error=err), 502
    now_s, when_s = db.iso(db.utcnow()), db.iso(when)
    with db.conn() as c:
        c.execute("BEGIN")
        c.execute("UPDATE posts SET scheduled_at = ?, updated_at = ? WHERE id = ?", (when_s, now_s, post_id))
        c.execute("UPDATE deliveries SET status='pending', attempts=0, next_attempt_at=NULL, remote_id=NULL, "
                  "remote_tried=0, error=NULL, late=0 WHERE post_id = ?", (post_id,))
        c.execute("COMMIT")
    scheduler.poke()
    return jsonify(ok=True, message=f"Moved to {fmt_when(when_s)}.")


@bp.route("/uploads/<path:name>")
def upload(name: str):
    return send_from_directory(db.UPLOAD_DIR, name)


# ---- settings ---------------------------------------------------------------

TEXT_SETTINGS = ["bluesky_handle", "bluesky_service", "late_policy", "late_minutes", "port"]
TUMBLR_SECRETS = ("tumblr_consumer_secret",)
THREADS_SECRETS = ("threads_app_secret", "imgbb_key")
MASTODON_TEXT = ["instance", "name"]


def _save_settings(f) -> bool:
    errors = []
    for num, label in (("late_minutes", "Late threshold"), ("port", "Port")):
        if not f.get(num, "").strip().isdigit():
            errors.append(f"{label} must be a number.")
    accounts = sites.mastodon_accounts()
    removing = [a for a in accounts[1:] if f.get(f"remove_{a.key}")]
    for a in removing:
        n = db.one("SELECT COUNT(*) AS n FROM deliveries WHERE platform = ? AND status IN "
                   "('pending','scheduled_remote','sending')", (a.key,))["n"]
        if n:
            errors.append(f"{a.label} still has {n} scheduled post(s). Untick {a.label} in "
                          f"{'that post' if n == 1 else 'those posts'} first, then remove the account.")
    for e in errors:
        flash(e, "error")
    if errors:
        return False
    restart = (f.get("port", "").strip() != settings.get("port")
               or ("1" if f.get("allow_lan") else "0") != settings.get("allow_lan"))
    for key in TEXT_SETTINGS:
        settings.set(key, f.get(key, "").strip())
    settings.set("allow_lan", "1" if f.get("allow_lan") else "0")
    _save_tumblr(f)

    for a in accounts:
        if a in removing:
            continue
        old_base = a.base
        for name in MASTODON_TEXT:
            key = f"{a.key}_{name}"
            if key in f:
                settings.set(key, f[key].strip())
        if a.base != old_base:
            # A new server: forget the old one's limit, then ask the new one.
            settings.set(f"{a.key}_char_limit", "")
            if a.base:
                a.fetch_char_limit()

    for key in ["bluesky_app_password", *TUMBLR_SECRETS, *THREADS_SECRETS] + [f"{a.key}_token" for a in accounts if a not in removing]:
        if f.get(key, "").strip():
            settings.set(key, f[key].strip())
        if f.get(f"clear_{key}"):
            settings.set(key, "")
    if f.get("threads_token", "").strip():
        Threads().new_token(f["threads_token"].strip())
    elif f.get("clear_threads_token"):
        Threads().new_token("")

    if removing:
        for a in removing:
            for name in MASTODON_TEXT + ["char_limit", "token"]:
                settings.set(f"{a.key}_{name}", "")
            flash(f"Removed {a.label}.", "ok")
        settings.set_mastodon_extra_ids([n for n in settings.mastodon_extra_ids()
                                         if f"mastodon{n}" not in {a.key for a in removing}])
    if restart:
        flash("Restart the app (or the PC) for the port or network change to take effect.", "warn")
    return True


def _save_tumblr(f) -> None:
    t = Tumblr()
    if "tumblr_consumer_key" in f:
        new_key = f["tumblr_consumer_key"].strip()
        old_key = settings.get("tumblr_consumer_key")
        if old_key and new_key != old_key and t.is_connected():
            # The login keys belong to the old app, so they won't work with the new one.
            t.disconnect()
            flash("The Tumblr app key changed, so Tumblr was disconnected. Click Connect Tumblr again.", "warn")
        settings.set("tumblr_consumer_key", new_key)
    if f.get("tumblr_blog") and f["tumblr_blog"] in [b["name"] for b in t.blogs()]:
        settings.set("tumblr_blog", f["tumblr_blog"])
    if f.get("tumblr_disconnect"):
        t.disconnect()
        flash("Disconnected Tumblr. Scheduled posts that Tumblr is holding will still go out there.", "ok")


def _add_mastodon_account() -> str:
    """Make room for one more Mastodon account. Returns its key.

    Numbers are never reused, so old posts keep pointing at the account they went to."""
    ids = settings.mastodon_extra_ids()
    used = [int(r["platform"][8:]) for r in db.rows("SELECT DISTINCT platform FROM deliveries")
            if r["platform"][8:].isdigit()]
    n = max([1, *ids, *used]) + 1
    settings.set_mastodon_extra_ids(ids + [n])
    return f"mastodon{n}"


@bp.route("/settings", methods=["GET", "POST"])
def settings_page():
    if request.method == "POST":
        if not _save_settings(request.form):
            return redirect(url_for("web.settings_page"))
        if request.form.get("add_mastodon"):
            key = _add_mastodon_account()
            flash("Settings saved. Fill in the new Mastodon account below.", "ok")
            return redirect(url_for("web.settings_page") + f"#{key}")
        flash("Settings saved.", "ok")
        return redirect(url_for("web.settings_page"))
    values = {k: settings.get(k) for k in TEXT_SETTINGS + ["allow_lan"]}
    accounts = [{"key": a.key, "label": a.label, "instance": a.setting("instance"), "name": a.setting("name"),
                 "char_limit": a.char_limit, "has_token": bool(a.setting("token")), "first": i == 0}
                for i, a in enumerate(sites.mastodon_accounts())]
    has_secret = {k: bool(settings.get(k)) for k in ("bluesky_app_password", *TUMBLR_SECRETS, *THREADS_SECRETS)}
    t = Tumblr()
    tumblr = {"consumer_key": settings.get("tumblr_consumer_key"), "connected": t.is_connected(),
              "user": settings.get("tumblr_user"), "blog": t.blog, "blogs": t.blogs(),
              "callback": url_for("web.tumblr_callback", _external=True)}
    th = Threads()
    expires = th.expires()
    threads = {"has_token": th.is_configured(), "user": th.username,
               "expires": fmt_when(expires) if expires else "",
               "expiring": bool(expires) and db.parse(expires) - db.utcnow() < timedelta(days=7)}
    return render_template("settings.html", values=values, has_secret=has_secret, accounts=accounts,
                           tumblr=tumblr, threads=threads, storage=settings.secret_storage_name())


@bp.post("/settings/test/<key>")
def test_platform(key: str):
    """Save whatever is in the form, then try logging in."""
    if key not in sites.keys():
        abort(404)
    if not _save_settings(request.form):
        return redirect(url_for("web.settings_page"))
    p = get(key)
    anchor = f"#{key}"
    if isinstance(p, Tumblr) and not p.is_connected():
        flash("Tumblr: fill in the app's keys and click Connect Tumblr first.", "error")
    elif not isinstance(p, Tumblr) and not p.is_configured():
        flash(f"{p.label}: fill in the login details first.", "error")
    else:
        try:
            who = p.test()
            limit = f" Posts can be up to {p.char_limit:,} characters." if p.kind == "mastodon" else ""
            if isinstance(p, Threads) and p.expires():
                limit = f" The login is good until {fmt_when(p.expires())}, and the app renews it every week."
            flash(f"Saved. {p.label}: connected as {who}.{limit}", "ok")
            if isinstance(p, Threads) and not imagehost.is_configured():
                flash("Threads: add an ImgBB API key too if you want to post images there.", "warn")
        except PublishError as e:
            flash(str(e), "error")
    return redirect(url_for("web.settings_page") + anchor)


@bp.post("/settings/tumblr/connect")
def tumblr_connect():
    """Save the form, then send the user to Tumblr to allow the app to post."""
    if not _save_settings(request.form):
        return redirect(url_for("web.settings_page"))
    t = Tumblr()
    if not t.has_app_keys():
        flash("Tumblr: paste the app's OAuth consumer key and secret first.", "error")
        return redirect(url_for("web.settings_page") + "#tumblr")
    try:
        page, token, secret = t.start_connect(url_for("web.tumblr_callback", _external=True))
    except PublishError as e:
        hint = "" if "callback" in str(e) else " Check the OAuth consumer key and secret."
        flash(f"{e}.{hint}", "error")
        return redirect(url_for("web.settings_page") + "#tumblr")
    session["tumblr_oauth"] = {"token": token, "secret": secret}
    return redirect(page)


@bp.route("/settings/tumblr/callback")
def tumblr_callback():
    """Tumblr sends the user back here after they allow (or refuse) the app."""
    pending = session.pop("tumblr_oauth", None)
    token, verifier = request.args.get("oauth_token"), request.args.get("oauth_verifier")
    back = redirect(url_for("web.settings_page") + "#tumblr")
    if not verifier:
        flash("Tumblr wasn't connected (permission wasn't given). Click Connect Tumblr to try again.", "error")
        return back
    if not pending or pending.get("token") != token:
        flash("That Tumblr sign-in had expired. Click Connect Tumblr to try again.", "error")
        return back
    t = Tumblr()
    try:
        t.finish_connect(pending["token"], pending["secret"], verifier)
        who = t.test()
    except PublishError as e:
        flash(str(e), "error")
        return back
    more = " You can pick another of your blogs under Tumblr." if len(t.blogs()) > 1 else ""
    flash(f"Connected to Tumblr as {who}.{more}", "ok")
    return back


# ---- backup and restore -----------------------------------------------------

@bp.post("/settings/backup")
def make_backup():
    passphrase = request.form.get("passphrase", "")
    if passphrase or request.form.get("confirm"):
        if len(passphrase) < 8:
            flash("Choose a passphrase of at least 8 characters, or leave both boxes empty.", "error")
            return redirect(url_for("web.settings_page") + "#backup")
        if passphrase != request.form.get("confirm", ""):
            flash("The two passphrases don't match.", "error")
            return redirect(url_for("web.settings_page") + "#backup")
    data = backup.create_backup(passphrase or None)
    return send_file(io.BytesIO(data), mimetype="application/zip", as_attachment=True,
                     download_name=backup.backup_filename())


@bp.post("/settings/restore")
def restore():
    upload = request.files.get("backup")
    if not upload or not upload.filename:
        flash("Choose a backup file to restore.", "error")
        return redirect(url_for("web.settings_page") + "#backup")
    try:
        result = backup.restore_backup(io.BytesIO(upload.read()), request.form.get("passphrase", ""),
                                       bool(request.form.get("skip_credentials")))
    except backup.BackupError as e:
        flash(f"Nothing was changed. {e}", "error")
        return redirect(url_for("web.settings_page") + "#backup")
    plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"  # noqa: E731
    msg = f"Restored {plural(result['posts'], 'post')} and {plural(result['images'], 'image')}"
    if result["backup_date"]:
        msg += f" from the backup made {fmt_when(result['backup_date'])}"
    msg += "."
    msg += (" Your passwords were restored too." if result["credentials"]
            else " Passwords weren't in the backup (or were skipped), so this PC's saved ones were kept.")
    flash(msg, "ok")
    if result["overdue"]:
        flash(f"{result['overdue']} post(s) whose time had already passed were marked Skipped instead of being "
              "sent, in case the old PC already sent them. Use Send now on any that didn't go out.", "warn")
    return redirect(url_for("web.calendar"))
