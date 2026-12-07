"""HTTP server: serves the UI and its JSON routes, but only to visitors signed in to CAI."""

from __future__ import annotations

import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .auth import USER_HEADER, AccessControl
from .client import ApiError
from .config import Settings
from .projects import get_project, project_jobs, search_projects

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
            if urllib.parse.urlparse(self.path).path.strip("/") == "health":
                return
            user = (self.headers.get(USER_HEADER) or "").strip() if self.headers else ""
            user = "".join(c if c.isprintable() and not c.isspace() else "?" for c in user[:64]) or "-"
            self.log_message('%s "%s" %s %s', user, self.requestline, getattr(code, "value", code), size)

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

    return Handler


def main() -> None:
    settings = Settings.from_env()
    if not settings.base_url:
        print("Warning: set CML_HOST (or run inside CAI).", file=sys.stderr)
    server = ThreadingHTTPServer((settings.bind_host, settings.port), make_handler(settings))
    print(f"CML Jobs Browser on http://{settings.bind_host}:{settings.port} "
          f"(CML: {settings.base_url or 'not configured'}, auth: {settings.auth_mode})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
