#!/usr/bin/env python3.12
"""
CML Jobs Browser - a tiny web UI for Cloudera Machine Learning API v2.

Search projects, select one, and see all of its jobs and job runs.
Uses only the Python standard library (Python 3.12+).

Configuration (environment variables):
  CML_HOST           Base URL of the CML workspace, e.g. https://ml-xxxx.cloudera.site
                     (falls back to CDSW_API_URL / CDSW_DOMAIN when running inside CML)
  CML_API_KEY        API v2 key (falls back to CDSW_APIV2_KEY)
  CML_VERIFY_SSL     "false" to skip TLS verification (self-signed certs). Default: true
  CML_CA_BUNDLE      Optional path to a CA bundle file
  CML_MAX_RUNS       Max runs fetched per job (default 500)
  CML_USAGE_LIMIT    Max /api/v2/usage records scanned per project for CAI links (default 5000)

Run:
  export CML_HOST=https://ml-xxxx.cloudera.site
  export CML_API_KEY=xxxxxxxx
  python3.12 cml_jobs_ui.py
  -> open http://127.0.0.1:8100
"""

from __future__ import annotations

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST, PORT = "127.0.0.1", 8100
PAGE_SIZE = 100
MAX_RUNS = int(os.environ.get("CML_MAX_RUNS", "500"))
USAGE_LIMIT = int(os.environ.get("CML_USAGE_LIMIT", "5000"))  # max usage records scanned per project


# --------------------------------------------------------------------------- #
# CML API client
# --------------------------------------------------------------------------- #
def _base_url() -> str:
    url = os.environ.get("CML_HOST") or os.environ.get("CDSW_API_URL", "")
    if not url and os.environ.get("CDSW_DOMAIN"):
        url = "https://" + os.environ["CDSW_DOMAIN"]
    url = url.rstrip("/")
    # CDSW_API_URL ends with /api/v1 - strip any api suffix, we add /api/v2 ourselves
    for suffix in ("/api/v1", "/api/v2"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


BASE_URL = _base_url()
API_KEY = os.environ.get("CML_API_KEY") or os.environ.get("CDSW_APIV2_KEY", "")


def _ssl_context() -> ssl.SSLContext:
    if os.environ.get("CML_VERIFY_SSL", "true").lower() in ("0", "false", "no"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context(cafile=os.environ.get("CML_CA_BUNDLE") or None)


SSL_CTX = _ssl_context()


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def api_get(path: str, params: dict | None = None) -> dict:
    """GET {BASE_URL}{path}?params with Bearer auth; returns parsed JSON."""
    if not BASE_URL or not API_KEY:
        raise ApiError(500, "CML_HOST and CML_API_KEY environment variables must be set.")
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
    url = f"{BASE_URL}{path}" + (f"?{query}" if query else "")
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {API_KEY}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            body = json.loads(body).get("message", body)
        except ValueError:
            pass
        raise ApiError(e.code, f"CML API {e.code} on {path}: {body}") from None
    except urllib.error.URLError as e:
        raise ApiError(502, f"Cannot reach CML at {BASE_URL}: {e.reason}") from None


def api_get_all(path: str, key: str, params: dict | None = None, limit: int | None = None) -> list:
    """Follow next_page_token until exhausted (or limit reached)."""
    params = dict(params or {}, page_size=PAGE_SIZE)
    items: list = []
    while True:
        data = api_get(path, params)
        items.extend(data.get(key) or [])
        token = data.get("next_page_token")
        if not token or (limit and len(items) >= limit):
            return items[:limit] if limit else items
        params["page_token"] = token


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


# --------------------------------------------------------------------------- #
# Handlers for the UI's JSON endpoints
# --------------------------------------------------------------------------- #
def search_projects(term: str) -> dict:
    params = {"sort": "name", "include_public_projects": "true"}
    if term:
        params["search_filter"] = json.dumps({"name": term})
    projects = api_get_all("/api/v2/projects", "projects", params, limit=200)
    return {
        "projects": [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "owner": (p.get("owner") or {}).get("username", ""),
                "description": p.get("description", ""),
                "visibility": p.get("visibility", ""),
                "updated_at": p.get("updated_at", ""),
            }
            for p in projects
        ]
    }


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def project_web_url(project: dict) -> str:
    """{CML_HOST}/{owner username}/{project slug}. Uses the project's `slug`; if it already
    includes the owner ("owner/slug") it is used as-is; if missing, it is derived from the name."""
    owner = (project.get("owner") or {}).get("username", "")
    slug = (project.get("slug") or "").strip("/") or _slugify(project.get("name", ""))
    path = slug if "/" in slug else f"{owner}/{slug}"
    return BASE_URL + "/" + "/".join(q(part) for part in path.split("/"))


def _ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _abs_url(url: str) -> str:
    if url and url.startswith("/"):
        return BASE_URL + url
    return url or ""


def fetch_usage(project: dict) -> list:
    """Usage records (/api/v2/usage) for this project, newest first."""
    params = {"search_filter": json.dumps({"project_name": project.get("name", "")}), "sort": "-created_at"}
    return api_get_all("/api/v2/usage", "usage_response", params, limit=USAGE_LIMIT)


def usage_links(project: dict, jobs: list, all_runs: list) -> dict:
    """Resolve CAI web links from the usage API's workload_url.

    A usage record is matched to a job run by id, or failing that by job name + start time
    (within 2 minutes). Returns {"runs": {run_id: url}, "project": url, "note": str}.
    """
    out = {"runs": {}, "project": "", "note": ""}
    try:
        records = fetch_usage(project)
    except ApiError as e:
        out["note"] = f"usage API unavailable ({e}); using constructed links"
        print(f"[links] {out['note']}", file=sys.stderr)
        return out

    slug = (project.get("slug") or "").split("/")[-1]
    runs = {r["id"]: r for job_runs in all_runs for r in job_runs if r.get("id")}
    job_name_to_ids: dict[str, list[str]] = {}
    for j in jobs:
        job_name_to_ids.setdefault(j.get("name", ""), []).append(j["id"])
    unmatched_by_job: dict[str, list[dict]] = {}
    for r in runs.values():
        unmatched_by_job.setdefault(r.get("job_id"), []).append(r)

    for rec in records:
        url = _abs_url(rec.get("workload_url", ""))
        if not url:
            continue
        info = rec.get("project_info") or {}
        if slug and info.get("slug") and info["slug"].split("/")[-1] != slug:
            continue  # same project name, different project
        run = runs.get(rec.get("id"))
        if run is None:  # fall back to job name + created time
            rec_ts = _ts(rec.get("created_at"))
            for job_id in job_name_to_ids.get(rec.get("name", ""), []):
                for cand in unmatched_by_job.get(job_id, []):
                    c_ts = _ts(cand.get("created_at"))
                    if rec_ts and c_ts and abs((rec_ts - c_ts).total_seconds()) <= 120 \
                            and cand["id"] not in out["runs"]:
                        run = cand
                        break
                if run:
                    break
        if run is None or run["id"] in out["runs"]:
            continue
        out["runs"][run["id"]] = url
        if not out["project"] and info.get("html_url"):
            out["project"] = _abs_url(info["html_url"])
        if len(out["runs"]) == len(runs):
            break

    out["note"] = (f"usage API: {len(records)} records scanned, {len(out['runs'])}/{len(runs)} runs linked")
    print(f"[links] project {project.get('name')!r}: {out['note']}", file=sys.stderr)
    return out


def project_jobs(project_id: str) -> dict:
    project = api_get(f"/api/v2/projects/{q(project_id)}")
    web = project_web_url(project)
    jobs = api_get_all(f"/api/v2/projects/{q(project_id)}/jobs", "jobs", {"sort": "name"})

    def runs_for(job: dict) -> list:
        return api_get_all(
            f"/api/v2/projects/{q(project_id)}/jobs/{q(job['id'])}/runs",
            "job_runs",
            {"sort": "-created_at"},
            limit=MAX_RUNS,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        all_runs = list(pool.map(runs_for, jobs))

    links = usage_links(project, jobs, all_runs)
    job_names = {j["id"]: j.get("name", "") for j in jobs}
    runs = [
        {
            "id": r.get("id"),
            "url": links["runs"].get(r.get("id")) or f"{web}/engines/{q(r.get('id') or '')}",
            "url_from_usage": r.get("id") in links["runs"],
            "job_id": r.get("job_id"),
            "job_name": job_names.get(r.get("job_id"), ""),
            "status": (r.get("status") or "").replace("ENGINE_", ""),
            "created_at": r.get("created_at", ""),
            "running_at": r.get("running_at", ""),
            "finished_at": r.get("finished_at", ""),
            "creator": (r.get("creator") or {}).get("username", ""),
            "cpu": r.get("cpu"),
            "memory": r.get("memory"),
            "arguments": r.get("arguments", ""),
        }
        for job_runs in all_runs
        for r in job_runs
    ]
    runs.sort(key=lambda r: r["created_at"] or "", reverse=True)

    job_rows = []
    for job, job_runs in zip(jobs, all_runs):
        last = max(job_runs, key=lambda r: r.get("created_at") or "", default={})
        job_rows.append(
            {
                "id": job.get("id"),
                "name": job.get("name"),
                "script": job.get("script", ""),
                "type": job.get("type", ""),
                "parent_id": job.get("parent_id") or "",
                "schedule": job.get("english_schedule") or job.get("schedule", ""),
                "paused": job.get("paused", False),
                "cpu": job.get("cpu"),
                "memory": job.get("memory"),
                "gpu": job.get("nvidia_gpu"),
                "runtime": job.get("runtime_identifier") or job.get("kernel", ""),
                "creator": (job.get("creator") or {}).get("username", ""),
                "updated_at": job.get("updated_at", ""),
                "run_count": len(job_runs),
                "last_status": (last.get("status") or "").replace("ENGINE_", ""),
                "last_run_at": last.get("created_at", ""),
            }
        )

    return {
        "project": {
            "id": project.get("id"),
            "name": project.get("name"),
            "owner": (project.get("owner") or {}).get("username", ""),
            "description": project.get("description", ""),
            "url": links["project"] or web,
            "links_note": links["note"],
        },
        "jobs": job_rows,
        "runs": runs,
        "max_runs_per_job": MAX_RUNS,
    }


# --------------------------------------------------------------------------- #
# HTTP server
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: dict) -> None:
        self._send(status, json.dumps(obj).encode(), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        url = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(url.query)
        parts = [p for p in url.path.split("/") if p]
        try:
            if url.path in ("/", "/index.html"):
                self._send(200, INDEX_HTML.encode(), "text/html; charset=utf-8")
            elif parts == ["api", "projects"]:
                self._json(200, search_projects(qs.get("q", [""])[0].strip()))
            elif len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "jobs":
                self._json(200, project_jobs(urllib.parse.unquote(parts[2])))
            elif len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "usage":
                project = api_get(f"/api/v2/projects/{q(urllib.parse.unquote(parts[2]))}")
                self._json(200, {"usage_response": fetch_usage(project)})
            elif parts == ["api", "config"]:
                self._json(200, {"host": BASE_URL, "has_key": bool(API_KEY)})
            else:
                self._json(404, {"error": "Not found"})
        except ApiError as e:
            self._json(e.status if 400 <= e.status < 600 else 502, {"error": str(e)})
        except Exception as e:  # pragma: no cover
            self._json(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>CML Jobs Browser</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#f6f7f9; --card:#fff; --text:#1d2330; --muted:#6b7385; --line:#e3e6ec;
          --accent:#2f6fde; --accent-bg:#eaf1fd; }
  * { box-sizing: border-box; }
  body { margin:0; font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
         background:var(--bg); color:var(--text); }
  header { height:53px; padding:0 24px 0 12px; background:var(--card); border-bottom:1px solid var(--line);
           display:flex; align-items:center; gap:12px; }
  header h1 { font-size:17px; margin:0; }
  header .host { color:var(--muted); font-size:12px; margin-top:3px; }
  #toggle { width:32px; height:32px; border:1px solid var(--line); border-radius:6px; background:#fff;
            cursor:pointer; display:grid; place-items:center; color:var(--muted); padding:0; flex:none; }
  #toggle:hover { color:var(--accent); border-color:var(--accent); }
  #toggle svg { transition: transform .2s; }
  .collapsed #toggle svg { transform: scaleX(-1); }
  .layout { display:grid; grid-template-columns: 320px 1fr; height: calc(100vh - 53px);
            transition: grid-template-columns .2s ease; }
  body.collapsed .layout { grid-template-columns: 0 1fr; }
  aside { border-right:1px solid var(--line); background:var(--card); display:flex; flex-direction:column;
          min-height:0; min-width:0; overflow:hidden; transition: visibility .2s; }
  aside > * { min-width:320px; }
  body.collapsed aside { visibility:hidden; border-right:none; }
  aside .search { padding:12px; border-bottom:1px solid var(--line); }
  input, select { font:inherit; padding:7px 10px; border:1px solid var(--line); border-radius:6px; background:#fff; }
  aside input { width:100%; }
  #projects { list-style:none; margin:0; padding:0; overflow:auto; flex:1; }
  #projects li { padding:10px 14px; border-bottom:1px solid var(--line); cursor:pointer; }
  #projects li:hover { background:#f3f5f8; }
  #projects li.active { background:var(--accent-bg); border-left:3px solid var(--accent); padding-left:11px; }
  #projects .pname { font-weight:600; }
  #projects .pmeta { color:var(--muted); font-size:12px; }
  main { overflow:auto; padding:20px 24px; min-width:0; }
  .tw { overflow-x:auto; border-radius:8px; }
  .hint { font-size:12px; color:var(--muted); font-weight:400; }
  #runs-head { scroll-margin-top:8px; }
  .muted { color:var(--muted); }
  .error { color:#b42318; background:#fef3f2; border:1px solid #fecdca; padding:10px 12px; border-radius:6px; }
  h2 { margin:0 0 4px; font-size:20px; }
  h3 { margin:26px 0 10px; font-size:15px; display:flex; align-items:center; gap:10px; }
  h3 .count { color:var(--muted); font-weight:400; }
  .toolbar { display:flex; gap:8px; margin-left:auto; font-weight:400; }
  table { width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:8px; overflow:hidden; }
  th, td { text-align:left; padding:7px 10px; border-bottom:1px solid var(--line); vertical-align:top; white-space:nowrap; }
  td.wrap { white-space:normal; overflow-wrap:anywhere; min-width:110px; max-width:320px; }
  /* jobs table: fixed column proportions (see <colgroup>), long values clipped with a hover tooltip */
  table.jobs { table-layout:fixed; min-width:980px; }
  .jobs td { white-space:normal; overflow:hidden; }
  .jobs .clip { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .jobs td.c-name { overflow-wrap:break-word; }
  .jobs td.c-name .by { color:var(--muted); font-size:12px; margin-top:2px; }
  .jobs td.c-script .clip { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:12.5px; }
  .jobs td.c-runtime .rt { font-size:12.5px; overflow-wrap:anywhere; }
  .jobs td.c-runtime .repo { color:var(--muted); font-size:11px; }
  .jobs td.c-last .muted { font-size:12px; margin-top:2px; }
  th { background:#f9fafb; font-size:12px; color:var(--muted); font-weight:600; position:sticky; top:0; }
  tr:last-child td { border-bottom:none; }
  tbody tr:hover { background:#fafbfc; }
  .job-link { color:var(--accent); cursor:pointer; }
  .badge { display:inline-block; padding:1px 8px; border-radius:10px; font-size:11px; font-weight:600; background:#eef0f4; color:#4a5263; }
  .SUCCEEDED { background:#e7f6ec; color:#1a7f37; }
  .FAILED, .TIMEDOUT { background:#fdecec; color:#c62828; }
  .RUNNING, .STARTING, .SCHEDULING { background:#e8f0fe; color:#1a56c7; }
  .STOPPED, .STOPPING, .SKIPPED, .UNKNOWN { background:#f2f2f2; color:#555; }
  .PAUSED { background:#fff4e0; color:#a15c00; }
  .graph-wrap { background:var(--card); border:1px solid var(--line); border-radius:8px; overflow:auto; max-height:70vh; }
  .graph-wrap svg { display:block; }
  .graph-wrap .node { cursor:pointer; }
  .graph-wrap .node rect.box { fill:#fff; stroke:var(--line); }
  .graph-wrap .node:hover rect.box, .graph-wrap .node.sel rect.box { stroke:var(--accent); stroke-width:2; }
  .graph-wrap .edge { fill:none; stroke:#aab2c0; stroke-width:1.5; }
  .graph-wrap .edge.sel { stroke:var(--accent); stroke-width:2.5; }
  .legend { display:flex; gap:14px; font-size:12px; color:var(--muted); margin:8px 0 0; flex-wrap:wrap; }
  .legend i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:5px; vertical-align:-1px; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
  .chip { border:1px solid var(--line); background:var(--card); border-radius:14px; padding:3px 10px; font-size:12px; cursor:pointer; }
  .chip:hover { border-color:var(--accent); }
  .chip i { display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:6px; }
  a.ext { color:var(--muted); text-decoration:none; margin-left:5px; display:inline-flex; vertical-align:-2px; }
  a.ext:hover { color:var(--accent); }
  a.run-link { color:var(--accent); text-decoration:none; }
  a.run-link:hover { text-decoration:underline; }
  h2 a.ext svg { width:15px; height:15px; }
    .empty { padding:18px; text-align:center; color:var(--muted); background:var(--card); border:1px solid var(--line); border-radius:8px; }
</style>
</head>
<body>
<header>
  <button id="toggle" title="Hide/show projects sidebar ( [ )" aria-label="Toggle projects sidebar" aria-expanded="true">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5">
      <rect x="1.5" y="2.5" width="13" height="11" rx="1.5"/><line x1="6" y1="2.5" x2="6" y2="13.5"/>
      <polyline points="11,6 9,8 11,10"/></svg>
  </button>
  <h1>CML Jobs Browser</h1><span class="host" id="host"></span></header>
<div class="layout">
  <aside>
    <div class="search"><input id="search" placeholder="Search projects by name..." autofocus></div>
    <ul id="projects"></ul>
  </aside>
  <main id="main"><p class="muted">Search for a project and select it to see its jobs and job runs.</p></main>
</div>
<script>
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt = (ts) => ts ? new Date(ts).toLocaleString() : "";
const pad2 = (n) => String(n).padStart(2, "0");
const fmtShort = (ts) => { if (!ts) return ""; const d = new Date(ts); if (isNaN(d)) return ts;
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
const badge = (s) => s ? `<span class="badge ${esc(s)}">${esc(s)}</span>` : "";
function duration(a, b) {
  if (!a) return "";
  const ms = (b ? new Date(b) : new Date()) - new Date(a);
  if (isNaN(ms) || ms < 0) return "";
  const s = Math.round(ms / 1000), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + "h " : "") + (h || m ? m + "m " : "") + (s % 60) + "s" + (b ? "" : " (running)");
}
async function getJSON(url) {
  const r = await fetch(url);
  const data = await r.json().catch(() => ({error: r.statusText}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

// ---- retractable sidebar ----
function setSidebar(collapsed) {
  document.body.classList.toggle("collapsed", collapsed);
  $("#toggle").setAttribute("aria-expanded", String(!collapsed));
  try { localStorage.setItem("sidebarCollapsed", collapsed ? "1" : "0"); } catch (e) {}
  if (!collapsed) setTimeout(() => $("#search").focus(), 200);
}
try { if (localStorage.getItem("sidebarCollapsed") === "1") setSidebar(true); } catch (e) {}
$("#toggle").onclick = () => setSidebar(!document.body.classList.contains("collapsed"));
document.addEventListener("keydown", (e) => {
  if (e.key === "[" && !e.ctrlKey && !e.metaKey && !e.altKey &&
      !["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) {
    e.preventDefault();
    setSidebar(!document.body.classList.contains("collapsed"));
  }
});

fetch("/api/config").then(r => r.json()).then(c => {
  $("#host").textContent = c.host ? c.host : "CML_HOST not set";
});

// ---- project search ----
let searchTimer, searchSeq = 0, activeProject = null;
async function searchProjects() {
  const seq = ++searchSeq, term = $("#search").value.trim();
  $("#projects").innerHTML = `<li class="muted">Searching...</li>`;
  try {
    const {projects} = await getJSON("/api/projects?q=" + encodeURIComponent(term));
    if (seq !== searchSeq) return;
    $("#projects").innerHTML = projects.length ? projects.map(p => `
      <li data-id="${esc(p.id)}" class="${p.id === activeProject ? "active" : ""}">
        <div class="pname">${esc(p.name)}</div>
        <div class="pmeta">${esc(p.owner)} · ${esc(p.visibility)}</div>
      </li>`).join("") : `<li class="muted">No projects found.</li>`;
  } catch (e) {
    if (seq === searchSeq) $("#projects").innerHTML = `<li><div class="error">${esc(e.message)}</div></li>`;
  }
}
$("#search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(searchProjects, 300); });
$("#projects").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  document.querySelectorAll("#projects li").forEach(x => x.classList.toggle("active", x === li));
  loadProject(li.dataset.id);
});
searchProjects();
// reopen the project from the URL (#<project_id>) after a reload; with no project, keep the sidebar open
window.addEventListener("DOMContentLoaded", () => {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id) loadProject(id); else setSidebar(false);
});

// ---- project detail ----
let data = null, loadSeq = 0;
async function loadProject(id) {
  activeProject = id;
  history.replaceState(null, "", "#" + encodeURIComponent(id));
  const seq = ++loadSeq;
  $("#main").innerHTML = `<p class="muted">Loading jobs and job runs...</p>`;
  try {
    const d = await getJSON("/api/projects/" + encodeURIComponent(id) + "/jobs");
    if (seq !== loadSeq) return;
    data = d;
    render();
  } catch (e) {
    if (seq === loadSeq) $("#main").innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}

function render() {
  const {project, jobs, runs} = data;
  const statuses = [...new Set(runs.map(r => r.status))].sort();
  $("#main").innerHTML = `
    <h2>${esc(project.name)}${extLink(project.url, "Open project in CAI")}</h2>
    <div class="muted" title="${esc(project.links_note)}">${esc(project.owner)} · ${esc(project.id)}${project.description ? " · " + esc(project.description) : ""}</div>
    ${jobs.length ? `
    <h3>Job dependencies <span class="toolbar"><span class="hint">click a job to see its runs</span></span></h3>
    <div id="deps">${renderDeps(jobs)}</div>` : ""}

    <h3>Jobs <span class="count">(${jobs.length})</span></h3>
    ${jobs.length ? `<div class="tw"><table class="jobs">
      <colgroup><col style="width:15%"><col style="width:24%"><col style="width:12%"><col style="width:9%">
        <col style="width:22%"><col style="width:5%"><col style="width:13%"></colgroup><thead><tr>
      <th>Name</th><th>Script</th><th>Type / Schedule</th><th>Resources</th><th>Runtime</th>
      <th>Runs</th><th>Last run</th></tr></thead><tbody>
      ${jobs.map(j => `<tr>
        <td class="c-name"><span class="job-link" data-job="${esc(j.id)}" title="Show runs of this job">${esc(j.name)}</span>
            ${j.paused ? badge("PAUSED") : ""}${j.creator ? `<div class="by">by ${esc(j.creator)}</div>` : ""}</td>
        <td class="c-script"><div class="clip" title="${esc(j.script)}">${esc(j.script)}</div></td>
        <td class="c-type"><div class="clip">${esc(j.type)}</div>
            ${j.schedule ? `<div class="clip muted" title="${esc(j.schedule)}">${esc(j.schedule)}</div>` : ""}
            ${j.parent_id ? `<div class="clip muted" title="after ${esc(jobName(j.parent_id))}">after ${esc(jobName(j.parent_id))}</div>` : ""}</td>
        <td><div class="clip">${esc(j.cpu)} vCPU</div><div class="clip">${esc(j.memory)} GB</div>${j.gpu ? `<div class="clip">${esc(j.gpu)} GPU</div>` : ""}</td>
        <td class="c-runtime" title="${esc(j.runtime)}">${runtimeCell(j.runtime)}</td>
        <td>${j.run_count}</td>
        <td class="c-last">${j.last_status ? badge(j.last_status) + `<div class="clip muted" title="${fmt(j.last_run_at)}">${fmtShort(j.last_run_at)}</div>` : `<span class="muted">never run</span>`}</td>
      </tr>`).join("")}</tbody></table></div>` : `<div class="empty">No jobs in this project.</div>`}


    <h3 id="runs-head">Job runs <span class="count" id="runcount"></span>
      <span class="toolbar">
        <select id="f-job"><option value="">All jobs</option>
          ${jobs.map(j => `<option value="${esc(j.id)}">${esc(j.name)}</option>`).join("")}</select>
        <select id="f-status"><option value="">All statuses</option>
          ${statuses.map(s => `<option>${esc(s)}</option>`).join("")}</select>
      </span>
    </h3>
    <div id="runs"></div>`;
  $("#f-job").onchange = renderRuns;
  $("#f-status").onchange = renderRuns;
  document.querySelectorAll("#main a[target=_blank]").forEach(a => a.addEventListener("click", e => e.stopPropagation()));
  document.querySelectorAll(".job-link").forEach(el => el.onclick = () => {
    $("#f-job").value = el.dataset.job; renderRuns();
    $("#runs-head").scrollIntoView({behavior: "smooth"});
  });
  renderRuns();
  $("#main").scrollTop = 0;
}

// "docker.repo.com/cloudera/ml-runtime-jupyterlab-python3.10-standard:2024.02.1-b4"
//   -> image name + tag on the first line, registry path below it in small grey text
function runtimeCell(rt) {
  if (!rt) return `<span class="repo">—</span>`;
  const i = rt.lastIndexOf("/");
  return i < 0 ? `<div class="rt">${esc(rt)}</div>`
    : `<div class="rt">${esc(rt.slice(i + 1))}</div><div class="clip repo">${esc(rt.slice(0, i))}</div>`;
}

const EXT_ICON = `<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6">
  <path d="M9 2.5h4.5V7"/><path d="M13.5 2.5 7 9"/><path d="M11.5 9.5v3.5a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1H7"/></svg>`;
const extLink = (url, title) => url ? `<a class="ext" href="${esc(url)}" target="_blank" rel="noopener" title="${esc(title)}">${EXT_ICON}</a>` : "";

const jobName = (id) => (data.jobs.find(j => j.id === id) || {}).name || id;
const STATUS_COLOR = {SUCCEEDED:"#1a7f37", FAILED:"#c62828", TIMEDOUT:"#c62828", RUNNING:"#1a56c7",
                      STARTING:"#1a56c7", SCHEDULING:"#1a56c7"};
const statusColor = (s) => STATUS_COLOR[s] || (s ? "#8a919e" : "#d5d9e0");
const trunc = (s, n) => (s = String(s ?? "")).length > n ? s.slice(0, n - 1) + "…" : s;

// Each CML job has at most one parent (parent_id), so dependencies form a forest.
// Lay each tree out left-to-right: depth -> column, leaves get consecutive rows,
// parents are centred on their children.
function renderDeps(jobs) {
  const byId = new Map(jobs.map(j => [j.id, j]));
  const kids = new Map(jobs.map(j => [j.id, []]));
  const roots = [];
  for (const j of jobs) {
    if (j.parent_id && byId.has(j.parent_id) && j.parent_id !== j.id) kids.get(j.parent_id).push(j);
    else roots.push(j);
  }
  const linked = jobs.filter(j => kids.get(j.id).length || (j.parent_id && byId.has(j.parent_id)));
  const standalone = roots.filter(j => !kids.get(j.id).length);
  const chips = (list) => `<div class="chips">${list.map(j => `
      <span class="chip job-link" data-job="${esc(j.id)}" title="${esc(j.type)}${j.schedule ? " · " + esc(j.schedule) : ""}">
      <i style="background:${statusColor(j.last_status)}"></i>${esc(j.name)}${j.paused ? " (paused)" : ""}</span>`).join("")}</div>`;

  if (!linked.length)
    return `<div class="empty">No dependencies: all ${jobs.length} job(s) run independently.${chips(jobs)}</div>`;

  const pos = new Map(), seen = new Set();
  let row = 0, maxDepth = 0;
  function place(j, depth) {
    if (seen.has(j.id)) return null;          // guards against cycles
    seen.add(j.id);
    maxDepth = Math.max(maxDepth, depth);
    const ys = kids.get(j.id).map(k => place(k, depth + 1)).filter(y => y !== null);
    const y = ys.length ? (ys[0] + ys[ys.length - 1]) / 2 : row++;
    pos.set(j.id, {depth, y});
    return y;
  }
  roots.filter(j => kids.get(j.id).length).forEach(r => { place(r, 0); row += 0.35; });
  linked.filter(j => !seen.has(j.id)).forEach(j => { place(j, 0); row += 0.35; });  // cyclic leftovers

  const NW = 190, NH = 50, CG = 56, RG = 14, PAD = 16;
  const X = (d) => PAD + d * (NW + CG), Y = (r) => PAD + r * (NH + RG);
  const width = X(maxDepth) + NW + PAD, height = Y(row - 0.35) + PAD - RG;

  const edges = [...pos.keys()].map(id => byId.get(id)).filter(j => j.parent_id && pos.has(j.parent_id)).map(j => {
    const p = pos.get(j.parent_id), c = pos.get(j.id);
    const x1 = X(p.depth) + NW, y1 = Y(p.y) + NH / 2, x2 = X(c.depth) - 2, y2 = Y(c.y) + NH / 2;
    return `<path class="edge" data-from="${esc(j.parent_id)}" data-to="${esc(j.id)}" marker-end="url(#arrow)"
      d="M${x1},${y1} C${x1 + CG / 2},${y1} ${x2 - CG / 2},${y2} ${x2},${y2}"/>`;
  }).join("");

  const nodes = [...pos.entries()].map(([id, p]) => {
    const j = byId.get(id), x = X(p.depth), y = Y(p.y);
    const sub = [j.last_status || "never run", j.paused ? "paused" : "", j.type === "cron" ? j.schedule : ""]
      .filter(Boolean).join(" · ");
    return `<g class="node job-link" data-job="${esc(id)}" transform="translate(${x},${y})">
      <title>${esc(j.name)}\n${esc(j.script)}\nType: ${esc(j.type)}${j.schedule ? "\nSchedule: " + esc(j.schedule) : ""}\nRuns: ${j.run_count}${j.last_run_at ? "\nLast run: " + esc(fmt(j.last_run_at)) : ""}\nClick to show its runs</title>
      <rect class="box" width="${NW}" height="${NH}" rx="6"/>
      <rect width="5" height="${NH}" rx="2" fill="${statusColor(j.last_status)}"/>
      <text x="14" y="21" font-size="13" font-weight="600" fill="#1d2330">${esc(trunc(j.name, 23))}</text>
      <text x="14" y="38" font-size="11" fill="#6b7385">${esc(trunc(sub, 29))}</text>
    </g>`;
  }).join("");

  return `<div class="graph-wrap"><svg width="${width}" height="${height}" font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif">
      <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
        <path d="M0,0 L10,5 L0,10 z" fill="#aab2c0"/></marker></defs>
      ${edges}${nodes}</svg></div>
    <div class="legend">
      <span>Arrow = the next job runs after the previous one completes. Colour = last run status:</span>
      <span><i style="background:#1a7f37"></i>succeeded</span><span><i style="background:#c62828"></i>failed / timed out</span>
      <span><i style="background:#1a56c7"></i>running</span><span><i style="background:#8a919e"></i>stopped / other</span>
      <span><i style="background:#d5d9e0"></i>never run</span></div>
    ${standalone.length ? `<div class="muted" style="margin-top:14px">Jobs without dependencies (${standalone.length}):</div>${chips(standalone)}` : ""}`;
}

function highlightJob(id) {
  document.querySelectorAll("#deps .node").forEach(n => n.classList.toggle("sel", n.dataset.job === id));
  document.querySelectorAll("#deps .edge").forEach(e => e.classList.toggle("sel", !!id && (e.dataset.from === id || e.dataset.to === id)));
}

function renderRuns() {
  const job = $("#f-job").value, status = $("#f-status").value;
  highlightJob(job);
  const rows = data.runs.filter(r => (!job || r.job_id === job) && (!status || r.status === status));
  $("#runcount").textContent = `(${rows.length}${rows.length !== data.runs.length ? " of " + data.runs.length : ""})`;
  $("#runs").innerHTML = rows.length ? `<div class="tw"><table><thead><tr>
    <th>Run ID</th><th>Job</th><th>Status</th><th>Created</th><th>Started</th><th>Finished</th>
    <th>Duration</th><th>By</th><th>Arguments</th></tr></thead><tbody>
    ${rows.map(r => `<tr>
      <td><a class="run-link" href="${esc(r.url)}" target="_blank" rel="noopener" title="${r.url_from_usage ? "Open job run in CAI" : "Open job run in CAI (link guessed: run not found in usage API)"}">${esc(r.id)}</a></td><td>${esc(r.job_name)}</td><td>${badge(r.status)}</td>
      <td>${fmt(r.created_at)}</td><td>${fmt(r.running_at)}</td><td>${fmt(r.finished_at)}</td>
      <td>${duration(r.running_at, r.finished_at)}</td><td>${esc(r.creator)}</td>
      <td class="wrap muted">${esc(r.arguments)}</td></tr>`).join("")}
    </tbody></table></div>` : `<div class="empty">No job runs.</div>`;
}
</script>
</body>
</html>
"""


def main() -> None:
    if sys.version_info < (3, 12):
        print("Warning: this script targets Python 3.12+", file=sys.stderr)
    if not BASE_URL or not API_KEY:
        print("Warning: set CML_HOST and CML_API_KEY environment variables.", file=sys.stderr)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"CML Jobs Browser on http://{HOST}:{PORT}  (CML: {BASE_URL or 'not configured'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
