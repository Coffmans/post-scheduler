"""Start the Post Scheduler: the web page plus the background scheduler."""
import logging
import os
import socket
import sys
from logging.handlers import RotatingFileHandler

from waitress import create_server

from app import create_app, db, scheduler, settings


def listen(host: str, port: int) -> socket.socket:
    """Take the port for this copy of the app alone.

    On Windows, the web server's default lets a second program share a port that's
    in use, so an old copy left running could answer some requests and send posts
    too. SO_EXCLUSIVEADDRUSE makes a second copy fail here instead."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind((host, port))
        sock.listen(1024)
    except OSError:
        sock.close()
        raise
    return sock


def main() -> int:
    db.init()
    handlers = [RotatingFileHandler(db.DATA_DIR / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr:  # pythonw.exe has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("run")

    host = "0.0.0.0" if settings.get("allow_lan") == "1" else "127.0.0.1"
    port = int(os.environ.get("POSTSCHED_PORT") or settings.get("port") or 8080)
    app = create_app()
    try:
        # Bind the port before starting the scheduler, so a second copy of the
        # app exits here instead of running a second scheduler.
        server = create_server(app, sockets=[listen(host, port)], threads=4)
    except OSError as e:
        log.error("Port %s is in use (is Post Scheduler already running?): %s", port, e)
        return 1

    scheduler.Scheduler().start()
    log.info("Post Scheduler running at http://localhost:%s", port)
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
