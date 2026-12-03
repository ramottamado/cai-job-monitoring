# CML Jobs Browser

A small local web UI for the **Cloudera Machine Learning / Cloudera AI (CAI) API v2**. The user searches for a project; selecting it shows the project's job dependency graph, all its jobs, and all its job runs.

## Hard requirements (from the user)
- **Python 3.12**, **one single script**: `cml_jobs_ui.py`
- Serves on **127.0.0.1, port 8100**
- Standard library only (no pip installs); the UI is plain HTML/CSS/JS embedded in the script as `INDEX_HTML`, with no CDN or external assets
- Built from the CML API v2 Swagger spec (`swagger.json`, Swagger 2.0, no `host` field, Bearer API-key auth)

## Run
```bash
export CML_HOST=https://ml-xxxx.your-cml-domain   # workspace base URL
export CML_API_KEY=<API v2 key>
python3.12 cml_jobs_ui.py                         # open http://127.0.0.1:8100
```
Optional env vars: `CML_VERIFY_SSL=false` (self-signed certs), `CML_CA_BUNDLE`, `CML_MAX_RUNS` (runs fetched per job, default 500), `CML_USAGE_LIMIT` (usage records scanned per project, default 5000). Inside a CML session it falls back to `CDSW_API_URL` / `CDSW_DOMAIN` and `CDSW_APIV2_KEY`.

## Architecture (all in `cml_jobs_ui.py`)
**Python backend** (`ThreadingHTTPServer`), which calls CML with `urllib`:
- `api_get` / `api_get_all`: Bearer auth; `api_get_all` follows `next_page_token` (page_size 100)
- `search_projects(term)` → `GET /api/v2/projects?search_filter={"name": term}&include_public_projects=true&sort=name`
- `project_jobs(id)` → `GET /api/v2/projects/{id}`, `/projects/{id}/jobs`, then `/projects/{id}/jobs/{job_id}/runs?sort=-created_at` for each job (8 threads in parallel)
- `usage_links(...)` → `GET /api/v2/usage?search_filter={"project_name": name}`; matches each usage record to a job run by `id`, or failing that by job name + `created_at` within 120 s; ignores records whose `project_info.slug` differs. Gives run links (`workload_url`) and the project link (`project_info.html_url`).
- `project_web_url(project)` → fallback project URL: `{CML_HOST}/{owner.username}/{slug}`. The slug comes from `project.slug` (used as-is if it already contains `/`), otherwise it's derived from the project name.

Local JSON routes used by the UI:
| Route | Purpose |
|---|---|
| `/` | the UI |
| `/api/projects?q=` | project search |
| `/api/projects/{id}/jobs` | project + jobs + runs + links (one call) |
| `/api/projects/{id}/usage` | raw usage records (debug) |
| `/api/config` | shows the configured host |

**Frontend** (vanilla JS in `INDEX_HTML`):
- Left sidebar: search with a 300 ms debounce. It can be collapsed with the header button or the `[` key; the collapsed state is saved in localStorage. The selected project is kept in the URL hash (`#<project_id>`) so a reload reopens it. With no project selected, the sidebar is always open.
- Project view, top to bottom: project name (with an open-in-CAI icon) → **Job dependencies** → **Jobs** table → **Job runs** table.
- Dependency graph: hand-built SVG in `renderDeps()`. A job has at most one `parent_id`, so the dependencies form a set of trees, laid out left to right (depth = column, parents centred on their children). Each box has a status-coloured bar (last run status). Jobs without dependencies are shown as clickable tags under the graph. Clicking a job highlights it and its arrows, filters the runs table to that job and scrolls to it. The graph has a max height of 70vh and scrolls inside its box.
- Jobs table: `table-layout: fixed` with `<colgroup>` percentages (Name 15, Script 24, Type/Schedule 12, Resources 9, Runtime 22, Runs 5, Last run 13), min-width 980px. Long values are cut off with an ellipsis and shown in full on hover. "by <creator>" goes under the name; Runtime shows the image name, with the registry path below it in small grey text.
- Job runs table: filters by job and by status. Each run ID links to CAI (from usage, otherwise `{project_url}/engines/{run_id}`); a guessed link is marked as such in its hover text.

## Decisions made — don't undo without asking
- **No links to individual jobs.** The API's `Job.id` ("public identifier") is not the ID that CAI's job page addresses use. Trying to derive it from usage `workload_url` was abandoned; the user asked for job links to be removed.
- Run links and the project link stay.
- The dependency graph is **not pinned/sticky** and **cannot be hidden**; it sits at the top and scrolls normally. (Both were tried earlier and the user removed them.)
- The jobs table columns were tuned at the user's request (Script and Runtime wider, Type/Schedule narrower).

## Testing
There's no real CML workspace available here, so everything was verified against a mock:
- `tests/mock_cml.py`: fake CML API on `127.0.0.1:9999` (expects `Authorization: Bearer testkey`). It covers projects with and without a slug, a dependency forest with standalone jobs, paginated runs, and usage records covering each matching case (by ID, by name+time, a different project with the same name, a relative URL, a job with no usage records).
- Run it with: `python3 tests/mock_cml.py & CML_HOST=http://127.0.0.1:9999 CML_API_KEY=testkey python3.12 cml_jobs_ui.py`
- UI checks were done with Playwright + Chrome (no JS errors, layout at 1400/1920 px with the sidebar open and closed).

## Not yet checked against a real workspace
- The exact format of usage `workload_url` and whether usage `id` equals the job run `id`. If links misbehave, look at `/api/projects/{id}/usage`.
- Whether `/api/v2/usage` needs extra permissions. On error, the app falls back to constructed links and prints a `[links]` line to stderr.
- Whether the `project_name` search filter matches exactly or by substring. Matching by run ID makes this safe either way.
