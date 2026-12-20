"""Every site the app can post to. To add one (X, Threads...), write a class
like mastodon.py or bluesky.py and list it in all_platforms().

Mastodon can have several accounts (Fosstodon, me.dm, ...). Each one is its
own "platform" with its own key: "mastodon" for the first, then "mastodon2",
"mastodon3" and so on, as added in Settings."""
from __future__ import annotations

import re

from .. import settings
from .base import Delivery, Platform, PublishError
from .bluesky import Bluesky
from .mastodon import Mastodon

_MASTODON_KEY = re.compile(r"mastodon([2-9]|[1-9]\d+)?")


def mastodon_accounts() -> list[Mastodon]:
    return [Mastodon("mastodon")] + [Mastodon(f"mastodon{n}") for n in settings.mastodon_extra_ids()]


def all_platforms() -> list[Platform]:
    return [*mastodon_accounts(), Bluesky()]


def keys() -> list[str]:
    return [p.key for p in all_platforms()]


def known(key: str) -> bool:
    """True for any key a post may have been sent with, including removed accounts."""
    return key == "bluesky" or bool(_MASTODON_KEY.fullmatch(key))


def get(key: str) -> Platform:
    if key == "bluesky":
        return Bluesky()
    if _MASTODON_KEY.fullmatch(key):
        return Mastodon(key)
    raise KeyError(key)
