"""Project, job, run and CAI-link lookups. Every project goes through AccessControl first."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .auth import AccessControl, Viewer
from .client import ApiError, CmlClient, q

jobs_logger = logging.getLogger("cml_jobs.jobs")
projects_logger = logging.getLogger("cml_jobs.projects")
links_logger = logging.getLogger("cml_jobs.links")


_JOB_COUNT_TTL = 60.0
_job_counts: dict[str, tuple[float, int | None]] = {}
_job_counts_lock = threading.Lock()


def job_count(client: CmlClient, project_id: str) -> int | None:
    """Number of jobs in a project (cached 60 s); None if the jobs can't be listed."""
    now = time.monotonic()
    with _job_counts_lock:
        hit = _job_counts.get(project_id)
    if hit and now - hit[0] < _JOB_COUNT_TTL:
        return hit[1]
    try:
        count = len(client.get_all(f"/api/v2/projects/{q(project_id)}/jobs", "jobs"))
    except ApiError as e:
        jobs_logger.warning("job count for project %r failed: %s", project_id, e)
        count = None
    with _job_counts_lock:
        _job_counts[project_id] = (now, count)
    return count


def search_projects(access: AccessControl, viewer: Viewer, term: str, with_job_counts: bool = False) -> dict:
    params = {"sort": "name", "include_public_projects": "true"}
    if term:
        params["search_filter"] = json.dumps({"name": term})
    if access.settings.include_all_projects or viewer.is_admin:
        try:
            projects = access.client.get_all("/api/v2/projects", "projects",
                                             {**params, "include_all_projects": "true"}, limit=200)
        except ApiError as e:  # key is not an admin's: fall back to what it can list
            projects_logger.warning("include_all_projects refused, falling back: %s", e)
            projects = access.client.get_all("/api/v2/projects", "projects", params, limit=200)
    else:
        projects = access.client.get_all("/api/v2/projects", "projects", params, limit=200)
    projects = access.visible(viewer, projects)
    counts: dict = {}
    if with_job_counts:
        ids = [p.get("id") for p in projects if p.get("id")]
        with ThreadPoolExecutor(max_workers=8) as pool:
            counts = dict(zip(ids, pool.map(lambda pid: job_count(access.client, pid), ids)))
    return {
        "projects": [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "owner": (p.get("owner") or {}).get("username", ""),
                "description": p.get("description", ""),
                "visibility": p.get("visibility", ""),
                "updated_at": p.get("updated_at", ""),
                **({"job_count": counts.get(p.get("id"))} if with_job_counts else {}),
            }
            for p in projects
        ]
    }


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def project_web_url(base_url: str, project: dict) -> str:
    """{CML_HOST}/{owner username}/{project slug}. Uses the project's `slug`; if it already
    includes the owner ("owner/slug") it is used as-is; if missing, it is derived from the name."""
    owner = (project.get("owner") or {}).get("username", "")
    slug = (project.get("slug") or "").strip("/") or _slugify(project.get("name", ""))
    path = slug if "/" in slug else f"{owner}/{slug}"
    return base_url + "/" + "/".join(q(part) for part in path.split("/"))


def _ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _abs_url(base_url: str, url: str) -> str:
    if url and url.startswith("/"):
        return base_url + url
    return url or ""


def fetch_usage(client: CmlClient, project: dict) -> list:
    """Usage records (/api/v2/usage) for this project, newest first."""
    params = {"search_filter": json.dumps({"project_name": project.get("name", "")}), "sort": "-created_at"}
    return client.get_all("/api/v2/usage", "usage_response", params, limit=client.settings.usage_limit)


def usage_links(client: CmlClient, project: dict, jobs: list, all_runs: list) -> dict:
    """Resolve CAI web links from the usage API's workload_url.

    A usage record is matched to a job run by id, or failing that by job name + start time
    (within 2 minutes). Returns {"runs": {run_id: url}, "project": url, "note": str}.
    """
    out = {"runs": {}, "project": "", "note": ""}
    try:
        records = fetch_usage(client, project)
    except ApiError as e:
        out["note"] = f"usage API unavailable ({e}); using constructed links"
        links_logger.warning("%s", out["note"])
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
        url = _abs_url(client.base_url, rec.get("workload_url", ""))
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
            out["project"] = _abs_url(client.base_url, info["html_url"])
        if len(out["runs"]) == len(runs):
            break

    out["note"] = (f"usage API: {len(records)} records scanned, {len(out['runs'])}/{len(runs)} runs linked")
    links_logger.info("project %r: %s", project.get("name"), out["note"])
    return out


def get_project(access: AccessControl, viewer: Viewer, project_id: str) -> dict:
    """The project, if the viewer may see it; otherwise the same 404 as a missing one."""
    not_found = ApiError(404, "Project not found")
    try:
        project = access.client.get(f"/api/v2/projects/{q(project_id)}")
    except ApiError as e:
        if e.status in (403, 404):
            raise not_found from None
        raise
    if not access.can_see(viewer, project):
        raise not_found
    return project


def project_jobs(client: CmlClient, project: dict) -> dict:
    project_id = project.get("id", "")
    web = project_web_url(client.base_url, project)
    jobs = client.get_all(f"/api/v2/projects/{q(project_id)}/jobs", "jobs", {"sort": "name"})

    max_runs = client.settings.max_runs

    def runs_for(job: dict) -> list:
        return client.get_all(
            f"/api/v2/projects/{q(project_id)}/jobs/{q(job['id'])}/runs",
            "job_runs",
            {"sort": "-created_at"},
            limit=max_runs,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        all_runs = list(pool.map(runs_for, jobs))

    links = usage_links(client, project, jobs, all_runs)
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
        "max_runs_per_job": max_runs,
    }
