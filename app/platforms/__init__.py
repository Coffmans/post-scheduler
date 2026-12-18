"""Every site the app can post to. To add one (X, Threads...), write a class
like mastodon.py or bluesky.py and add it to PLATFORMS."""
from .base import Delivery, Platform, PublishError
from .bluesky import Bluesky
from .mastodon import Mastodon

PLATFORMS: dict[str, Platform] = {p.key: p for p in (Mastodon(), Bluesky())}


def get(key: str) -> Platform:
    return PLATFORMS[key]


def all_platforms() -> list[Platform]:
    return list(PLATFORMS.values())
