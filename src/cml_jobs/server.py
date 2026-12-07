"""HTTP server: serves the UI and its JSON routes, but only to visitors signed in to CAI."""

from __future__ import annotations

import json
import logging
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .auth import USER_HEADER, AccessControl
from .client import ApiError
from .config import Settings
from .projects import get_project, project_jobs, search_projects

request_logger = logging.getLogger("cml_jobs.request")
http_logger = logging.getLogger("cml_jobs.http")
server_logger = logging.getLogger("cml_jobs.server")

# one format for every line; deploy/app_launcher.py uses the same one
LOG_FORMAT = "[%(asctime)s] %(levelname)s %(name)s: %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"


def setup_logging() -> None:
    """Log to stderr (CAI's application log). Level from CML_LOG_LEVEL, default INFO."""
    level = os.environ.get("CML_LOG_LEVEL", "INFO").upper()
    valid = level in logging.getLevelNamesMapping()
    logging.basicConfig(level=level if valid else "INFO", format=LOG_FORMAT, datefmt=LOG_DATEFMT,
                        stream=sys.stderr)
    if not valid:
        server_logger.warning("CML_LOG_LEVEL=%r is not a log level; using INFO", level)


STATIC = Path(__file__).parent / "static"
STATIC_FILES = {
    "": ("index.html", "text/html; charset=utf-8"),
    "index.html": ("index.html", "text/html; charset=utf-8"),
    "static/app.css": ("app.css", "text/css; charset=utf-8"),
    "static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "static/vendor/bootstrap.min.css": ("vendor/bootstrap.min.css", "text/css; charset=utf-8"),
}


def make_handler(settings: Settings) -> type[BaseHTTPRequestHandler]:
    access = AccessControl(settings)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, obj: dict) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json")

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802
            url = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(url.query)
            path = url.path.strip("/")
            parts = [p for p in path.split("/") if p]
            if path == "health":  # liveness only: no CAI call, nothing sensitive
                return self._send(200, b"ok", "text/plain")
            try:
                viewer = access.viewer(self.headers)
                if viewer is None:  # not signed in to CAI: show nothing
                    return self._send(401, b"", "text/plain")
                if path in STATIC_FILES:
                    name, ctype = STATIC_FILES[path]
                    return self._send(200, (STATIC / name).read_bytes(), ctype)
                if parts == ["api", "projects"]:
                    self._json(200, search_projects(access, viewer, qs.get("q", [""])[0].strip(),
                                                         with_job_counts=qs.get("counts", [""])[0] == "1"))
                elif len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "jobs":
                    project = get_project(access, viewer, urllib.parse.unquote(parts[2]))
                    self._json(200, project_jobs(access.client, project))
                elif parts == ["api", "config"]:
                    self._json(200, {"host": settings.base_url, "user": viewer.username,
                                     "role": viewer.role})
                else:
                    self._json(404, {"error": "Not found"})
            except ApiError as e:
                self._json(e.status if 400 <= e.status < 600 else 502, {"error": str(e)})
            except Exception as e:  # pragma: no cover
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

        def log_request(self, code="-", size="-") -> None:
            """One line per request, starting with the visitor (Remote-User, or "-" if none).
            /health is not logged: CAI polls it constantly."""
            # a request too broken to parse has no .path (http.server still answers it with 400)
            if urllib.parse.urlparse(getattr(self, "path", "")).path.strip("/") == "health":
                return
            headers = getattr(self, "headers", None)
            user = (headers.get(USER_HEADER) or "").strip() if headers else ""
            user = "".join(c if c.isprintable() and not c.isspace() else "?" for c in user[:64]) or "-"
            request_logger.info('%s "%s" %s', user, getattr(self, "requestline", ""), getattr(code, "value", code))

        def log_message(self, format: str, *args) -> None:  # http.server's own errors (bad requests etc.)
            http_logger.warning(format, *args)

    return Handler


def main() -> None:
    setup_logging()
    settings = Settings.from_env()
    if not settings.base_url:
        server_logger.warning("CML_HOST is not set (and not running inside CAI)")
    server = ThreadingHTTPServer((settings.bind_host, settings.port), make_handler(settings))
    server_logger.info("CML Jobs Browser on http://%s:%s (CML: %s, auth: %s)", settings.bind_host,
                    settings.port, settings.base_url or "not configured", settings.auth_mode)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
