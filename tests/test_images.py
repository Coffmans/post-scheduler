from app import images
from conftest import make_image


def test_big_photo_shrinks_under_bluesky_limit(tmp_path):
    p = tmp_path / "big.jpg"
    p.write_bytes(make_image(size=(4000, 3000), noise=True))
    assert p.stat().st_size > 1_000_000
    data, mime, (w, h) = images.prepare(p, 976_000)
    assert len(data) <= 976_000 and mime == "image/jpeg" and max(w, h) <= 2000


def test_validate_rejects_non_images():
    import pytest
    with pytest.raises(ValueError):
        images.validate(b"hello")
    assert images.validate(make_image("PNG")) == ".png"
