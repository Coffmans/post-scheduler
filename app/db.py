"""SQLite storage and time helpers. All times are stored as UTC ISO strings."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("POSTSCHED_DATA") or ROOT / "data")
UPLOAD_DIR = DATA_DIR / "uploads"

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    text          TEXT NOT NULL DEFAULT '',
    image_file    TEXT,
    alt_text      TEXT NOT NULL DEFAULT '',
    scheduled_at  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    series_id     TEXT      -- shared by the posts of one weekly repeat
);
CREATE TABLE IF NOT EXISTS deliveries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id         INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    platform        TEXT NOT NULL,
    -- pending | scheduled_remote | sending | sent | failed | skipped
    status          TEXT NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    remote_id       TEXT,
    remote_tried    INTEGER NOT NULL DEFAULT 0,
    url             TEXT,
    error           TEXT,
    sent_at         TEXT,
    late            INTEGER NOT NULL DEFAULT 0,
    UNIQUE (post_id, platform)
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def configure(data_dir: Path) -> None:
    """Point the app at a different data folder (used by tests)."""
    global DATA_DIR, UPLOAD_DIR
    DATA_DIR = Path(data_dir)
    UPLOAD_DIR = DATA_DIR / "uploads"


def init() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with conn() as c:
        c.executescript(SCHEMA)
        # Databases (and backups) made before weekly repeats don't have this column yet.
        if "series_id" not in {r["name"] for r in c.execute("PRAGMA table_info(posts)")}:
            c.execute("ALTER TABLE posts ADD COLUMN series_id TEXT")


@contextmanager
def conn():
    c = sqlite3.connect(DATA_DIR / "scheduler.db", timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.execute("PRAGMA journal_mode = WAL")
    try:
        yield c
    finally:
        c.close()


def rows(sql: str, args=()) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql: str, args=()) -> sqlite3.Cursor:
    with conn() as c:
        return c.execute(sql, args)


# ---- time helpers ---------------------------------------------------------

def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
