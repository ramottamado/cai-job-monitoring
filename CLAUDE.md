# CML Jobs Browser

A small local web UI for the **Cloudera Machine Learning / Cloudera AI (CAI) API v2**. The user searches for a project; selecting it shows the project's job dependency graph, all its jobs, and all its job runs.

## Layout (uv project, Python >=3.12, standard library only at runtime)
- `src/cml_jobs/`: `config.py` (env settings), `client.py` (API v2 client), `auth.py` (visitor check), `projects.py` (projects/jobs/runs/usage links), `server.py` (HTTP), `static/` (index.html, app.css, app.js, `vendor/bootstrap.min.css`; relative URLs only)
- `deploy/apps.json` + `deploy/app_launcher.py`: CAI Application (subdomain `jobs-browser`, public). See **Deploy and release** below.
- `tests/`: `mock_cml.py` (fake CML on :9999, expects `Bearer testkey`; projects p1 private/ana + collaborator carol, p2 public, p3 private/dina) and pytest tests

## Run
```bash
uv sync
CML_AUTH_MODE=server-key CML_HOST=https://<cai-domain> CML_API_KEY=<key> uv run cml-jobs   # local, http://127.0.0.1:8100
uv run pytest
```
Env: `CML_API_KEY` (required: the app's dedicated API v2 key, set on the CAI app as a secret), `CML_HOST` (falls back to `CDSW_API_URL`/`CDSW_DOMAIN`), `CML_AUTH_MODE` (`proxy-user` default | `server-key` for local use), `CML_INCLUDE_ALL_PROJECTS` (true only for an admin key), `CML_API_V1_KEY` (optional, an MLAdmin's v1 key: shows the visitor's role), `CML_VERIFY_SSL`, `CML_CA_BUNDLE`, `CML_MAX_RUNS`, `CML_USAGE_LIMIT`, `CML_LOG_LEVEL` (default INFO), port from `CDSW_APP_PORT` / `CML_PORT` (default 8100).

## Public app + auth (important)
The CAI app has `bypass_authentication: true`, so the app checks login itself (`auth.py`):
- **Who:** CAI's proxy adds `Remote-User` (username) and `Remote-User-Perm` only for visitors signed in to CAI, and strips client-sent copies (verified on this workspace, 2026-12-03). No `Remote-User` → **empty 401** on every path except `/health`.
- **Why not the visitor's own credentials:** verified that CAI's login cookie is *not* sent to `jobs-browser.<domain>` (only analytics cookies arrive), so cookie forwarding cannot work. Don't retry it.
- **What they see:** MLAdmins (see role detection below) see everything. Everyone else: the app calls CAI with its own key and shows only projects the visitor owns, is a direct collaborator on (`/projects/{id}/collaborators`, cached 60 s), or that are `public`. Hidden projects answer 404 like missing ones. Team-only access is not recognised (no API to list a team's users), so it fails closed. The key's own reach is the upper bound: a non-admin key only sees its owner's projects.

## Architecture
**Python backend** (`ThreadingHTTPServer`), which calls CML with `urllib`:
- `CmlClient.get` / `get_all`: Bearer auth; `get_all` follows `next_page_token` (page_size 100)
- `search_projects(term)` → `GET /api/v2/projects?search_filter={"name": term}&include_public_projects=true&sort=name`
- `project_jobs(id)` → `GET /api/v2/projects/{id}`, `/projects/{id}/jobs`, then `/projects/{id}/jobs/{job_id}/runs?sort=-created_at` for each job (8 threads in parallel)
- `usage_links(...)` → `GET /api/v2/usage?search_filter={"project_name": name}`; matches each usage record to a job run by `id`, or failing that by job name + `created_at` within 120 s; ignores records whose `project_info.slug` differs. Gives run links (`workload_url`) and the project link (`project_info.html_url`).
- `project_web_url(project)` → fallback project URL: `{CML_HOST}/{owner.username}/{slug}`. The slug comes from `project.slug` (used as-is if it already contains `/`), otherwise it's derived from the project name.

Local JSON routes used by the UI:
| Route | Purpose |
|---|---|
| `/` | the UI |
| `/api/projects?q=` | project search (`&counts=1` adds `job_count` per project: one jobs list per project, 8 threads, cached 60 s; `null` on error, logged as `[jobs]`) |
| `/api/projects/{id}/jobs` | project + jobs + runs + links (one call) |
| `/api/config` | configured host + signed-in username + role (or null) |
| `/health` | liveness, no auth (polling endpoint) |

Logging: standard `logging`, set up once in `server.setup_logging()` (stderr = CAI app log; level from `CML_LOG_LEVEL`, default INFO, invalid → INFO + warning). Every line is `[YYYY-MM-DD HH:MM:SS] LEVEL <logger>: message` (`LOG_FORMAT`); loggers `cml_jobs.request` (INFO, `<Remote-User or -> "GET /path HTTP/1.1" <status>`; `/health` not logged), `.links`, `.jobs`, `.projects`, `.role`, `.http` (http.server's own errors), `.server`. The launcher logs as `cml_jobs.launcher` with the same format via its own handler (the Jupyter kernel may already have configured logging). `log_request` uses `getattr` for `path`/`headers`/`requestline`: a request too broken to parse has none of them.

**Frontend** (vanilla JS in `static/`, styled with **Bootstrap 5.3.9 CSS**):
- Bootstrap is vendored at `static/vendor/bootstrap.min.css` (+ `bootstrap.LICENSE`), checked against npm's sha512, source-map line removed. No CDN; Bootstrap JS is not used (the UI's own JS covers every interaction). To upgrade: fetch the npm tarball, verify `dist.integrity`, copy `dist/css/bootstrap.min.css`.
- Bootstrap components: navbar, list-group (projects), cards (each section), `table table-sm table-hover`, `form-select-sm`, pill badges (`text-bg-success/danger/primary/warning/secondary` by status), spinners, `alert-danger`. `app.css` holds only what Bootstrap lacks: the collapsible grid layout, the fixed jobs-table columns and the SVG graph. Graph/legend colours use Bootstrap's hex values (`VARIANT_HEX` in app.js).
- Left sidebar: search with a 300 ms debounce. Each project shows its job count as a grey pill beside its name; the list renders first, then a second `counts=1` request fills the pills in. It can be collapsed with the header button or the `[` key; the collapsed state is saved in localStorage. The selected project is kept in the URL hash (`#<project_id>`) so a reload reopens it. With no project selected, the sidebar is always open.
- Project view, top to bottom: project name (with an open-in-CAI icon) → **Job dependencies** → **Jobs** table → **Job runs** table.
- Dependency graph: hand-built SVG in `renderDeps()`. A job has at most one `parent_id`, so the dependencies form a set of trees, laid out left to right (depth = column, parents centred on their children). Each box has a status-coloured bar (last run status). Jobs without dependencies are shown as clickable tags under the graph. Clicking a job highlights it and its arrows, filters the runs table to that job and scrolls to it. The graph has a max height of 70vh and scrolls inside its box.
- Jobs table: `table-layout: fixed` with `<colgroup>` percentages (Name 15, Script 24, Type/Schedule 12, Resources 9, Runtime 22, Runs 5, Last run 13), min-width 980px. Long values are cut off with an ellipsis and shown in full on hover. "by <creator>" goes under the name; Runtime shows the image name, with the registry path below it in small grey text.
- Job runs table: filters by job and by status. Each run ID links to CAI (from usage, otherwise `{project_url}/engines/{run_id}`); a guessed link is marked as such in its hover text.

## Decisions made — don't undo without asking
- **No links to individual jobs.** The API's `Job.id` ("public identifier") is not the ID that CAI's job page addresses use. Trying to derive it from usage `workload_url` was abandoned; the user asked for job links to be removed.
- Run links and the project link stay.
- The dependency graph is **not pinned/sticky** and **cannot be hidden**; it sits at the top and scrolls normally. (Both were tried earlier and the user removed them.)
- The jobs table columns were tuned at the user's request (Script and Runtime wider, Type/Schedule narrower).
- **Role detection (MLAdmin / MLUser / MLBusinessUser) is built in** (2026-12-04). Optional `CML_API_V1_KEY` = an **MLAdmin's v1 (legacy) API key**, sent as the Basic-auth username. `AccessControl.role()` calls `GET /api/v1/users/{Remote-User}` (cached 300 s, failures cached too and logged as `[role]`): `admin` true → MLAdmin, else `business_user` true → MLBusinessUser, else MLUser. With a non-admin key the `admin` field is absent → role `None` (never guess MLUser). `/api/config` returns `role`; the navbar shows it as a badge. **MLAdmin visitors see every project and its jobs, private ones included** (user's request, 2026-12-04): their `Viewer` is unrestricted and the search adds `include_all_projects=true` (on error it falls back without it and logs `[projects]`). This only reaches as far as `CML_API_KEY` does, so that key must be an admin's v2 key for it to work (verified live 2026-12-04: the current key is, and an MLAdmin saw others' private projects). MLUser and MLBusinessUser stay filtered. No business users on the workspace yet, so that branch is only tested against the mock. `Remote-User-Perm` is the permission on the app's project, not the role; API v2 has no role data.
- **Access stays as: `Remote-User` + one dedicated app key + per-visitor filtering** (2026-12-03). The login cookie was checked twice and never reaches the app. Letting users paste their own API key was offered and the user declined it.

## Deploy and release
- **What runs:** as of 2026-12-07 jobs-browser runs the **installed uv tool cml-jobs 0.2.3** (built from `956b1b6`, same wheel as GitHub release `v0.2.3`; confirmed from the app log: `INFO cml_jobs.launcher: running uv tool cml-jobs 0.2.3 (...)`). So **saving source files does not deploy**; a release does.
- **Launcher** (`deploy/app_launcher.py`): runs the `cml-jobs` uv tool if installed (found via `uv tool list` + `uv tool dir`; its own venv on the runtime's `/usr/local/bin/python3.12`). Otherwise `uv sync --frozen --no-dev --inexact` and run from source (then saved files go live on restart). `CML_JOBS_FROM_SOURCE=1` on the app forces source; `uv tool uninstall cml-jobs` goes back to source for good. With neither tool nor `pyproject.toml` it exits with a message. On a fall back to source it logs why. Chosen over `pip install --user`: keeps the cai-apps skill's run-through-uv rule and can't be confused with `uv sync`'s editable install.
- **CAI quirks (verified in the app 2026-12-07):** the launcher runs in a Jupyter kernel that sets `FORCE_COLOR=1` and `CLICOLOR_FORCE=1`, so uv wraps its output in ANSI codes (invisible in CAI's log viewer): every uv call whose output is parsed must pass `--color never`. The kernel also echoes the launcher's source lines into the app log, so look for the `cml_jobs.launcher` lines. App logs are only in the CAI UI (no API); to see what the app's container sees, have the launcher write to a file in the project temporarily (then remove it).
- **Release steps** (version is in `pyproject.toml` + `uv.lock` only):
  1. `uv version --bump patch` (or minor), commit `pyproject.toml` + `uv.lock` (the pre-commit hook runs the checks)
  2. `rm -rf dist && uv build --wheel`; note the wheel's SHA-256
  3. `git push`, `git tag -s v<ver> -m "cml-jobs <ver>"`, `git push origin v<ver>`
  4. `~/.local/bin/gh release create v<ver> dist/cml_jobs-<ver>-py3-none-any.whl deploy/app_launcher.py --title "cml-jobs <ver>" --notes-file <notes> --verify-tag` (notes: changes, install command with the release URL, SHA-256); download it back and compare the SHA-256
  5. Deploy: `uv tool install --force dist/cml_jobs-<ver>-py3-none-any.whl`, `cai_apps.py restart jobs-browser`, check `/health` → 200 and `/` → 401 signed out, ask the user to confirm the launcher's log line, update the version in "What runs" above
- A wheel can also be installed straight from a release URL: `uv tool install https://github.com/ramottamado/cai-job-monitoring/releases/download/v<ver>/cml_jobs-<ver>-py3-none-any.whl`.
- **cai-apps skill feedback:** https://github.com/ramottamado/skills/issues/2 (wheel/uv-tool launchers, the `FORCE_COLOR` finding, kernel echo and log advice). Post to it only after the user approves the exact text.

## Git
- Repo on `main`, remote `origin` = `git@github.com:ramottamado/cai-job-monitoring.git` (SSH; github.com's ED25519 host key is in `~/.ssh/known_hosts`, checked against GitHub's published fingerprint). `gh` is at `~/.local/bin/gh` (not on PATH), signed in as `ramottamado` via `GH_TOKEN` (can create releases, issues and comments).
- Author/committer come from the session's `GIT_AUTHOR_*` / `GIT_COMMITTER_*` env vars (no `user.name`/`user.email` in git config).
- **Every commit is SSH-signed** (repo-local config: `gpg.format ssh`, `commit.gpgsign true`, `user.signingkey key::<ed25519 key>` from the SSH agent at `SSH_AUTH_SOCK`). `git verify-commit` uses `gpg.ssh.allowedSignersFile` = `~/.config/git/allowed_signers`. For GitHub's "Verified" badge the key must be added to the account as a *signing* key.
- History before 2026-12-07 was rebuilt from the earlier Claude Code session's transcript and file snapshots, one commit per task, dated when the work was done. Don't rewrite pushed history without asking.

## Testing
**Before every commit** the hook `.githooks/pre-commit` runs `uv lock --check`, `uv run pyright` and `uv run pytest -q`, and blocks the commit if any fails (enabled per clone with `git config core.hooksPath .githooks`; it is set in this clone). It checks the working tree, not only what is staged. Pyright is the type checker inside VS Code's Pylance, so it reports the same errors the editor shows; both read `[tool.pyright]` in `pyproject.toml` (`standard` mode, `src` + `tests` + `deploy`). Pylance bundles its own Pyright version, so they can differ slightly; `uv lock --upgrade-package pyright` re-aligns. The PyPI `pyright` package downloads Node on first run (works here). Keep pyright at 0 errors and 0 warnings.

No real CML in dev; `uv run pytest` runs the app against `tests/mock_cml.py` (signed-out → empty 401, per-visitor project filtering, hidden → 404, run links, static files).

UI check (headless Chromium via Playwright, kept out of the project): the runtime image lacks Chromium's system libraries and there's no root. What works: `uv run --no-project --with playwright python -m playwright install chromium-headless-shell` with `PLAYWRIGHT_BROWSERS_PATH` in a temp dir; `apt-get download` the libs (libnspr4 libnss3 libatk1.0-0t64 libatk-bridge2.0-0t64 libxcomposite1 libxdamage1 libatspi2.0-0t64) using `-o Dir::State::Lists=<tmp> -o Dir::Cache=<tmp> -o Debug::NoLocking=1` after an `apt-get update` with the same options (the image's internal mirror doesn't resolve, archive.ubuntu.com does); `dpkg-deb -x` them and set `LD_LIBRARY_PATH`. Run the app locally with `env -u CDSW_APP_PORT CML_PORT=8101` and send `Remote-User: ana` via `extra_http_headers`. Last checked 2026-12-03 at 1400/1920 px, sidebar open and collapsed: no JS errors.

## Not yet checked against a real workspace
- The exact format of usage `workload_url` and whether usage `id` equals the job run `id`. If links misbehave, call `/api/v2/usage` directly (the app's raw-usage debug route was removed at the user's request, 2026-12-04: don't re-add it to the public app).
- Whether `/api/v2/usage` needs extra permissions. On error, the app falls back to constructed links and prints a `[links]` line to stderr.
- Whether the `project_name` search filter matches exactly or by substring. Matching by run ID makes this safe either way.
