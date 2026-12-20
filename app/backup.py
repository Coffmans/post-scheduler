"""Backup and restore: posts, images and settings in one .zip file.

Passwords and tokens are only included if you choose a passphrase. They are
then encrypted (scrypt + AES-256-GCM) so the file is safe to keep on a USB
stick or in OneDrive.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from . import db, scheduler, settings

FORMAT = "post-scheduler-backup"
VERSION = 1
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}
AAD = b"post-scheduler-credentials"
UPLOAD_NAME = re.compile(r"uploads/[A-Za-z0-9._-]+")
KEEP_SAFETY_BACKUPS = 5


class BackupError(Exception):
    pass


# ---- encryption -------------------------------------------------------------

def _key(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                          maxmem=128 * 1024 * 1024, dklen=32)


def encrypt(data: bytes, passphrase: str) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(passphrase, salt, **SCRYPT)).encrypt(nonce, data, AAD)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return {"kdf": "scrypt", **SCRYPT, "cipher": "aes-256-gcm",
            "salt": b64(salt), "nonce": b64(nonce), "ciphertext": b64(ct)}


def decrypt(blob: dict, passphrase: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        d = base64.b64decode
        key = _key(passphrase, d(blob["salt"]), int(blob["n"]), int(blob["r"]), int(blob["p"]))
        return AESGCM(key).decrypt(d(blob["nonce"]), d(blob["ciphertext"]), AAD)
    except InvalidTag:
        raise BackupError("That passphrase doesn't match this backup.")
    except (KeyError, ValueError, TypeError):
        raise BackupError("The passwords in this backup are damaged and can't be read.")


# ---- backup -----------------------------------------------------------------

def create_backup(passphrase: str | None) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        copy_path = Path(tmp) / "scheduler.db"
        with db.conn() as src:
            dst = sqlite3.connect(copy_path)
            src.backup(dst)
            # Secrets never go in the database copy, only (encrypted) in credentials.enc.
            for (key,) in dst.execute("SELECT key FROM settings").fetchall():
                if settings.is_secret(key):
                    dst.execute("DELETE FROM settings WHERE key = ?", (key,))
            dst.commit()
            dst.execute("PRAGMA journal_mode = DELETE")
            dst.execute("VACUUM")
            posts = dst.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
            dst.close()

        images = [f for f in db.UPLOAD_DIR.iterdir() if f.is_file()] if db.UPLOAD_DIR.exists() else []
        creds = {k: settings.get(k) for k in settings.secret_keys() if settings.get(k)} if passphrase else {}

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps({
                "format": FORMAT, "version": VERSION,
                "created_at": db.iso(db.utcnow()),
                "posts": posts, "images": len(images), "has_credentials": bool(creds),
            }, indent=2))
            z.write(copy_path, "scheduler.db")
            for f in images:
                z.write(f, f"uploads/{f.name}")
            if creds:
                z.writestr("credentials.enc", json.dumps(encrypt(json.dumps(creds).encode(), passphrase)))
        return buf.getvalue()


def backup_filename() -> str:
    return f"post-scheduler-backup-{datetime.now():%Y-%m-%d-%H%M}.zip"


def save_safety_backup() -> Path:
    """Keep a copy of the current data before a restore replaces it."""
    folder = db.DATA_DIR / "backups"
    folder.mkdir(exist_ok=True)
    path = folder / f"before-restore-{datetime.now():%Y-%m-%d-%H%M%S}.zip"
    path.write_bytes(create_backup(None))
    old = sorted(folder.glob("before-restore-*.zip"))
    for f in old[:-KEEP_SAFETY_BACKUPS]:
        f.unlink(missing_ok=True)
    return path


# ---- restore ----------------------------------------------------------------

def _check_db(path: Path) -> None:
    try:
        c = sqlite3.connect(path)
        try:
            ok = c.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            c.close()
    except sqlite3.DatabaseError:
        raise BackupError("The posts database in this backup is damaged.")
    if ok != "ok" or not {"posts", "deliveries", "settings"} <= tables:
        raise BackupError("The posts database in this backup is damaged.")


def restore_backup(fileobj, passphrase: str = "", skip_credentials: bool = False) -> dict:
    """Replace this PC's posts, images and settings with a backup's.

    Everything is checked before anything is changed. Returns a summary.
    """
    try:
        z = zipfile.ZipFile(fileobj)
        names = z.namelist()
        manifest = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise BackupError("That file isn't a Post Scheduler backup.")
    if manifest.get("format") != FORMAT or "scheduler.db" not in names:
        raise BackupError("That file isn't a Post Scheduler backup.")
    if int(manifest.get("version", 0)) > VERSION:
        raise BackupError("This backup was made by a newer version of Post Scheduler. Update the app first.")
    for name in names:
        if name in ("manifest.json", "scheduler.db", "credentials.enc", "uploads/"):
            continue
        if not UPLOAD_NAME.fullmatch(name):
            raise BackupError(f"This backup contains an unexpected file ({name}), so it wasn't restored.")

    creds = None
    if "credentials.enc" in names and not skip_credentials:
        if not passphrase:
            raise BackupError("This backup includes your passwords. Enter its passphrase, "
                              "or tick \"Restore without passwords\".")
        try:
            blob = json.loads(z.read("credentials.enc"))
        except ValueError:
            raise BackupError("The passwords in this backup are damaged and can't be read.")
        creds = json.loads(decrypt(blob, passphrase))

    with tempfile.TemporaryDirectory() as tmp:
        new_db = Path(tmp) / "scheduler.db"
        new_db.write_bytes(z.read("scheduler.db"))
        _check_db(new_db)

        # Pause the scheduler so nothing is sent halfway through the swap.
        if not scheduler.lock.acquire(timeout=120):
            raise BackupError("The app is busy sending a post. Try again in a minute.")
        try:
            safety = save_safety_backup()
            current = {k: settings.get(k) for k in settings.secret_keys()}

            src = sqlite3.connect(new_db)
            try:
                with db.conn() as dst:
                    src.backup(dst)
            finally:
                src.close()
            db.init()

            # Images: replace the folder's contents with the backup's.
            for f in db.UPLOAD_DIR.iterdir():
                if f.is_file():
                    f.unlink()
            images = 0
            for name in names:
                if UPLOAD_NAME.fullmatch(name):
                    (db.UPLOAD_DIR / name.split("/", 1)[1]).write_bytes(z.read(name))
                    images += 1

            # Passwords: from the backup if unlocked, otherwise keep this PC's.
            # Tokens of accounts the backup doesn't have are removed.
            wanted = set(settings.secret_keys())
            for key in sorted(wanted | set(current)):
                value = ((creds or {}).get(key) or current.get(key)) if key in wanted else ""
                settings.set(key, value or "")

            scheduler.recover_interrupted()
            # Posts whose time passed before the restore may already have gone out
            # from the old PC. Don't send them again automatically.
            overdue = db.execute(
                "UPDATE deliveries SET status = 'skipped', error = ? WHERE status = 'pending' "
                "AND post_id IN (SELECT id FROM posts WHERE scheduled_at <= ?)",
                ("Its time passed before this backup was restored. If it didn't go out, click Send now.",
                 db.iso(db.utcnow())),
            ).rowcount
            posts = db.one("SELECT COUNT(*) AS n FROM posts")["n"]
        finally:
            scheduler.lock.release()

    scheduler.poke()
    return {"posts": posts, "images": images, "credentials": creds is not None,
            "overdue": overdue, "safety_backup": safety, "backup_date": manifest.get("created_at")}
