import json
import logging
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import mock_cml
from cml_jobs.config import Settings
from cml_jobs.server import make_handler


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def mock():
    srv = serve(mock_cml.H)
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def start_app(mock_url, **kw):
    settings = Settings(base_url=mock_url, api_key="testkey", **kw)
    return serve(make_handler(settings))


@pytest.fixture(scope="module")
def app(mock):
    srv = start_app(mock)
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def get(url, user=None):
    headers = {"Remote-User": user} if user else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def project_ids(app, user):
    status, body = get(app + "/api/projects", user)
    assert status == 200
    return sorted(p["id"] for p in json.loads(body)["projects"])


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/static/app.css", "/static/vendor/bootstrap.min.css",
                                  "/api/projects", "/api/config",
                                  "/api/projects/p1/jobs", "/api/projects/p1/usage", "/nope"])
def test_signed_out_sees_nothing(app, path):
    assert get(app + path) == (401, b"")
    assert get(app + path, user="  ") == (401, b"")


def test_health_is_public(app):
    assert get(app + "/health") == (200, b"ok")


def test_owner_sees_own_and_public_projects(app):
    assert get(app + "/", "ana")[0] == 200
    assert get(app + "/static/app.js", "ana")[0] == 200
    status, css = get(app + "/static/vendor/bootstrap.min.css", "ana")
    assert status == 200 and b"Bootstrap  v5.3.9" in css
    assert project_ids(app, "ana") == ["p1", "p2"]
    status, body = get(app + "/api/projects/p1/jobs", "ana")
    data = json.loads(body)
    assert status == 200 and len(data["jobs"]) == 11 and data["runs"]
    assert any(r["url_from_usage"] for r in data["runs"])
    config = json.loads(get(app + "/api/config", "ana")[1])
    assert config["user"] == "ana" and config["role"] is None  # no v1 key configured


def test_collaborator_sees_project(app):
    assert project_ids(app, "carol") == ["p1", "p2"]
    assert get(app + "/api/projects/p1/jobs", "carol")[0] == 200


def test_outsider_sees_only_public(app):
    assert project_ids(app, "eve") == ["p2"]
    assert get(app + "/api/projects/p2/jobs", "eve")[0] == 200


@pytest.mark.parametrize("path", ["/api/projects/p1/jobs",
                                  "/api/projects/p3/jobs", "/api/projects/p999/jobs"])
def test_hidden_projects_look_missing(app, path):
    status, body = get(app + path, "eve")
    assert status == 404 and json.loads(body)["error"] == "Project not found"


def test_usage_debug_route_is_gone(app):
    status, body = get(app + "/api/projects/p1/usage", "ana")
    assert status == 404 and json.loads(body)["error"] == "Not found"


def test_server_key_mode_is_unfiltered(mock):
    srv = start_app(mock, auth_mode="server-key")
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        assert project_ids(url, None) == ["p1", "p2", "p3"]
    finally:
        srv.shutdown()


@pytest.mark.parametrize("v1_key, user, role", [
    ("v1key", "ana", "MLAdmin"), ("v1key", "carol", "MLBusinessUser"), ("v1key", "eve", "MLUser"),
    ("v1key", "nobody", None),   # unknown user: no role, page still works
    ("wrong", "ana", None),      # rejected key: no role, page still works
])
def test_role_from_api_v1(mock, v1_key, user, role):
    srv = start_app(mock, api_v1_key=v1_key)
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        status, body = get(url + "/api/config", user)
        assert status == 200 and json.loads(body)["role"] == role
    finally:
        srv.shutdown()


def test_role_needs_admin_field():
    from cml_jobs.auth import role_of
    assert role_of({"username": "x", "business_user": False}) is None  # non-admin key hides "admin"
    assert role_of({"admin": True, "business_user": True}) == "MLAdmin"


def test_mladmin_sees_every_project(mock):
    srv = start_app(mock, api_v1_key="v1key")
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        assert project_ids(url, "ana") == ["p1", "p2", "p3"]       # MLAdmin: dina's private p3 too
        assert get(url + "/api/projects/p3/jobs", "ana")[0] == 200
        assert project_ids(url, "carol") == ["p1", "p2"]           # MLBusinessUser: still filtered
        assert project_ids(url, "eve") == ["p2"]                   # MLUser: still filtered
        assert get(url + "/api/projects/p3/jobs", "eve")[0] == 404
    finally:
        srv.shutdown()


def test_project_job_counts(app):
    status, body = get(app + "/api/projects", "ana")
    assert "job_count" not in json.loads(body)["projects"][0]  # plain search stays one call
    status, body = get(app + "/api/projects?counts=1", "ana")
    assert status == 200
    assert {p["id"]: p["job_count"] for p in json.loads(body)["projects"]} == {"p1": 11, "p2": 2}


def test_request_log_names_visitor_and_skips_health(app, caplog):
    caplog.set_level(logging.INFO, logger="cml_jobs")
    get(app + "/health")
    get(app + "/api/config", "ana")
    get(app + "/api/projects?q=fraud")
    lines = [(r.name, r.levelname, r.getMessage()) for r in caplog.records if r.name == "cml_jobs.request"]
    assert not any("/health" in m for _, _, m in lines)
    assert ("cml_jobs.request", "INFO", 'ana "GET /api/config HTTP/1.1" 200') in lines
    assert ("cml_jobs.request", "INFO", '- "GET /api/projects?q=fraud HTTP/1.1" 401') in lines


def test_log_format():
    from cml_jobs.server import LOG_DATEFMT, LOG_FORMAT
    record = logging.LogRecord("cml_jobs.links", logging.WARNING, __file__, 1, "usage API %s", ("down",), None)
    line = logging.Formatter(LOG_FORMAT, LOG_DATEFMT).format(record)
    assert re.fullmatch(r"\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] WARNING cml_jobs.links: usage API down", line)


def test_malformed_request_is_logged_without_traceback(app, caplog, capfd):
    import socket
    caplog.set_level(logging.INFO, logger="cml_jobs")
    host, port = app.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port))) as s:
        s.sendall(b"BOGUS\r\n\r\n")
        reply = b"".join(iter(lambda: s.recv(4096), b""))  # a one-word request line gets an HTTP/0.9 reply
    assert b"Error code: 400" in reply
    assert "Traceback" not in capfd.readouterr().err
    assert any(r.name == "cml_jobs.request" and r.getMessage().endswith(" 400") for r in caplog.records)
