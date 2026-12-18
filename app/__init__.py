from __future__ import annotations

import secrets

from flask import Flask

from . import db


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024  # backups can be large; images are checked separately
    app.secret_key = _secret_key()
    from . import web
    app.register_blueprint(web.bp)

    @app.errorhandler(413)
    def too_big(_):
        return "That file is too large. Go back and choose a smaller one.", 413

    return app


def _secret_key() -> bytes:
    path = db.DATA_DIR / "secret_key"
    if path.exists():
        return path.read_bytes()
    key = secrets.token_bytes(32)
    path.write_bytes(key)
    return key
