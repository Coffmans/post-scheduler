"""App settings. Passwords and tokens go to Windows Credential Manager when
available (via keyring); otherwise they are kept in the local database."""
from __future__ import annotations

import logging
import os
import re

from . import db

log = logging.getLogger(__name__)

DEFAULTS = {
    "mastodon_instance": "https://fosstodon.org",
    "mastodon_char_limit": "500",
    "bluesky_handle": "",
    "bluesky_service": "https://bsky.social",
    "tumblr_consumer_key": "",
    "tumblr_blog": "",
    "late_policy": "send",      # send | skip
    "late_minutes": "10",
    "allow_lan": "0",
    "port": "8080",
}
SECRETS = {"mastodon_token", "bluesky_app_password",
           "tumblr_consumer_secret", "tumblr_token", "tumblr_token_secret",
           "threads_token", "threads_app_secret", "imgbb_key"}
KEYRING_SERVICE = "PostScheduler"

# The first Mastodon account uses the "mastodon_..." keys. Each extra account
# gets a number and uses "mastodon2_...", "mastodon3_..." and so on.
EXTRA_MASTODON = "mastodon_accounts"   # e.g. "2,3"
_EXTRA_TOKEN = re.compile(r"mastodon\d+_token")


def is_secret(key: str) -> bool:
    return key in SECRETS or bool(_EXTRA_TOKEN.fullmatch(key))


def mastodon_extra_ids() -> list[int]:
    raw = get(EXTRA_MASTODON)
    return [int(x) for x in raw.split(",") if x.strip().isdigit() and int(x) >= 2]


def set_mastodon_extra_ids(ids: list[int]) -> None:
    set(EXTRA_MASTODON, ",".join(str(i) for i in ids))


def secret_keys() -> list[str]:
    """Every password or token the app currently uses."""
    return sorted(SECRETS | {f"mastodon{n}_token" for n in mastodon_extra_ids()})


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
    if is_secret(key):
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
    if is_secret(key):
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
