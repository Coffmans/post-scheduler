"""Puts an image on the web for a moment, for sites that only take an image's
address (Threads). Uses ImgBB (https://api.imgbb.com), which needs a free key
and deletes each image by itself once its expiry time has passed."""
from __future__ import annotations

import base64

import requests

from . import settings
from .platforms.base import PublishError, network_error

UPLOAD_URL = "https://api.imgbb.com/1/upload"
EXPIRE_SECONDS = 3600   # ImgBB deletes the image an hour after upload
LABEL = "ImgBB (image hand-off)"


def is_configured() -> bool:
    return bool(settings.get("imgbb_key").strip())


def upload(data: bytes, name: str = "image") -> str:
    """Upload image bytes. Returns the image's direct address."""
    key = settings.get("imgbb_key").strip()
    if not key:
        raise PublishError(f"{LABEL}: add your free ImgBB API key in Settings to post images here", False)
    try:
        r = requests.request("POST", UPLOAD_URL, timeout=60,
                             params={"key": key, "expiration": str(EXPIRE_SECONDS)},
                             data={"image": base64.b64encode(data).decode(), "name": name})
    except requests.RequestException as e:
        raise network_error(e, LABEL)
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code != 200 or not (body.get("data") or {}).get("url"):
        err = body.get("error")
        msg = (err.get("message") if isinstance(err, dict) else err) or (r.text or "")[:200]
        code = r.status_code
        if code in (400, 401, 403) and "key" in str(msg).lower():
            raise PublishError(f"{LABEL}: the API key was refused ({msg}). Check it in Settings", False)
        raise PublishError(f"{LABEL}: {msg or 'upload failed'} (HTTP {code})",
                           retryable=code in (408, 429) or code >= 500)
    return body["data"]["url"]
