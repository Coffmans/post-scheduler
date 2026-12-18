"""Image checks and resizing."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps

ALLOWED = {"JPEG": ".jpg", "PNG": ".png", "GIF": ".gif", "WEBP": ".webp"}
MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}


def validate(data: bytes) -> str:
    """Return the file extension for an uploaded image, or raise ValueError."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format
            im.verify()
    except Exception:
        raise ValueError("That file doesn't look like an image.")
    if fmt not in ALLOWED:
        raise ValueError("Please use a JPG, PNG, GIF or WebP image.")
    return ALLOWED[fmt]


def info(path: Path) -> tuple[str, int, int]:
    with Image.open(path) as im:
        return im.format, im.width, im.height


def original(path: Path) -> tuple[bytes, str]:
    data = Path(path).read_bytes()
    fmt, _, _ = info(path)
    return data, MIME.get(fmt, "application/octet-stream")


def prepare(path: Path, max_bytes: int, max_dim: int = 2000) -> tuple[bytes, str, tuple[int, int]]:
    """Re-encode an image so it fits under max_bytes.

    Re-encoding also fixes phone rotation and strips metadata such as GPS
    location. Animated GIFs become their first frame.
    """
    with Image.open(path) as src:
        src.seek(0)
        im = ImageOps.exif_transpose(src)
        im.load()

    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    im.thumbnail((max_dim, max_dim))

    if has_alpha:
        rgba = im.convert("RGBA")
        buf = io.BytesIO()
        rgba.save(buf, "PNG", optimize=True)
        if buf.tell() <= max_bytes:
            return buf.getvalue(), "image/png", rgba.size
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")

    while True:
        for quality in (90, 85, 80, 75, 70, 60, 50):
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
            if buf.tell() <= max_bytes:
                return buf.getvalue(), "image/jpeg", im.size
        w, h = im.size
        if w < 200 or h < 200:
            raise ValueError("Couldn't shrink the image enough.")
        im = im.resize((int(w * 0.8), int(h * 0.8)), Image.LANCZOS)
