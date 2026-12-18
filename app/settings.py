"""App settings. Passwords and tokens go to Windows Credential Manager when
available (via keyring); otherwise they are kept in the local database."""
from __future__ import annotations

import logging
import os

from . import db

log = logging.getLogger(__name__)

DEFAULTS = {
    "mastodon_instance": "https://fosstodon.org",
    "mastodon_char_limit": "500",
    "bluesky_handle": "",
    "bluesky_service": "https://bsky.social",
    "late_policy": "send",      # send | skip
    "late_minutes": "10",
    "allow_lan": "0",
    "port": "8080",
}
SECRETS = {"mastodon_token", "bluesky_app_password"}
KEYRING_SERVICE = "PostScheduler"


def _keyring():
    if os.environ.get("POSTSCHED_NO_KEYRING"):
        return None
    try:
        import keyring
        from keyring.backends import fail

        kr = keyring.get_keyring()
        if isinstance(kr, fail.Keyring):
            return None
        if kr.__class__.__name__ == "ChainerBackend" and not getattr(kr, "backends", None):
            return None
        return keyring
    except Exception:  # pragma: no cover - depends on the machine
        return None


def _db_get(key: str) -> str | None:
    row = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return row["value"] if row else None


def _db_set(key: str, value: str | None) -> None:
    if value is None:
        db.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def get(key: str) -> str:
    if key in SECRETS:
        kr = _keyring()
        if kr:
            try:
                v = kr.get_password(KEYRING_SERVICE, key)
                if v:
                    return v
            except Exception as e:  # pragma: no cover
                log.warning("Credential Manager read failed: %s", e)
    v = _db_get(key)
    return v if v is not None else DEFAULTS.get(key, "")


def set(key: str, value: str) -> None:  # noqa: A001 - module-level API
    if key in SECRETS:
        kr = _keyring()
        if kr:
            try:
                if value:
                    kr.set_password(KEYRING_SERVICE, key, value)
                else:
                    try:
                        kr.delete_password(KEYRING_SERVICE, key)
                    except Exception:
                        pass
                _db_set(key, None)
                return
            except Exception as e:  # pragma: no cover
                log.warning("Credential Manager write failed, using local database: %s", e)
        _db_set(key, value or None)
        return
    _db_set(key, value)


def secret_storage_name() -> str:
    return "Windows Credential Manager" if _keyring() else "the app's local database"
