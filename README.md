# CML Jobs Browser

A small web UI for the **Cloudera AI (CAI, formerly Cloudera Machine Learning) API v2**. Search for a project, and see:

- its **job dependency graph** (which job triggers which), coloured by each job's last run status
- all its **jobs**: script, schedule, resources, runtime, number of runs and last run
- all its **job runs**, filterable by job and status, each linked to its page in CAI

The project list shows how many jobs each project has.

The backend is Python 3.12 using only the standard library. The frontend is plain JavaScript styled with a vendored copy of Bootstrap 5.3.9 CSS, with no CDN and no build step.

## Run it locally

You need [uv](https://docs.astral.sh/uv/) and a CAI API v2 key.

```bash
uv sync
CML_AUTH_MODE=server-key \
CML_HOST=https://<your-cai-domain> \
CML_API_KEY=<api-v2-key> \
uv run cml-jobs
```

Then open http://127.0.0.1:8100. In `server-key` mode there is no login check: you see everything the key can see, so only use it on your own machine.

## Deploy as a CAI Application

`deploy/apps.json` describes the application (subdomain `jobs-browser`), and `deploy/app_launcher.py` is its start script. The server listens on `CDSW_APP_PORT`. The launcher picks how to run it:

- **Wheel installed as a uv tool** (`uv tool install dist/cml_jobs-*.whl`): it runs that. The tool has its own environment, separate from the project's `.venv`.
- **No tool installed:** it runs `uv sync` and starts the app from source. This needs the project checked out at `/home/cdsw/job-monitoring`.
- `CML_JOBS_FROM_SOURCE=1` on the application: runs from source even when the tool is installed.

The launcher's first log line says which one it chose.

1. Create the application from `deploy/apps.json`, for example with the `cai_apps.py create` script from the [ramottamado/skills](https://github.com/ramottamado/skills) `cai-apps` skill, or by hand in the CAI UI using the same settings.
2. Set `CML_API_KEY` on the application as a secret: a dedicated API v2 key for the app.
3. Start or restart the application. To deploy a change later: when running from source, save the files and restart; when running the tool, build the wheel (`uv build --wheel`), reinstall it with `uv tool install --force dist/cml_jobs-*.whl` and restart. Code changes are ignored until the tool is reinstalled. To go back to running from source, `uv tool uninstall cml-jobs` and restart.

### Who sees what

The application is created with **public access** (`bypass_authentication: true`), so the app checks who the visitor is itself:

- CAI's proxy adds a `Remote-User` header only for visitors who are signed in to CAI. A request without it gets an empty `401` on every page except `/health`.
- The app calls CAI with its own key. It shows a visitor only the projects they own, the projects they are a direct collaborator on, and public projects. Other projects answer `404`, as if they did not exist. Access that comes only through a team is not recognised.
- If `CML_API_V1_KEY` is set, the visitor's site role is shown in the navbar. **MLAdmins see every project**, but only if `CML_API_KEY` belongs to an admin. Without that setting, admins are filtered like everyone else.
- The key's own access is the upper limit: with a non-admin key, the app can show at most the projects that key's owner can see.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `CML_API_KEY` | (required) | API v2 key the app calls CAI with |
| `CML_HOST` | from `CDSW_API_URL` / `CDSW_DOMAIN` | CAI address, e.g. `https://cai.example.com` |
| `CML_AUTH_MODE` | `proxy-user` | `proxy-user` (behind CAI's proxy) or `server-key` (local use, no login check) |
| `CML_API_V1_KEY` | (unset) | An MLAdmin's API v1 key, used to look up each visitor's role |
| `CML_INCLUDE_ALL_PROJECTS` | `false` | Search all projects. Set it only when `CML_API_KEY` is an admin's key |
| `CML_VERIFY_SSL` | `true` | Set `false` to skip TLS verification |
| `CML_CA_BUNDLE` | (system CAs) | CA bundle file for a private certificate authority |
| `CML_MAX_RUNS` | `500` | Most runs loaded per job |
| `CML_USAGE_LIMIT` | `5000` | Most usage records read when matching runs to their CAI links |
| `CML_LOG_LEVEL` | `INFO` | Log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). At `INFO`, every request is logged with the visitor's username |
| `CDSW_APP_PORT` / `CML_PORT` | `8100` | Port to listen on |

## Tests and type checks

```bash
uv run pytest
uv run pyright
```

Pyright is the type checker that VS Code's Pylance uses, configured in `pyproject.toml`. To run the lockfile check, Pyright and the tests before every commit, enable the repo's hook once per clone:

```bash
git config core.hooksPath .githooks
```

The tests start the app against `tests/mock_cml.py`, a fake CAI API, and check the login gate, per-visitor project filtering, role detection, run links and the static files.

## Project layout

```
src/cml_jobs/
  config.py     settings from the environment
  client.py     CAI API v2 client (Bearer auth, pagination)
  auth.py       visitor check, project filtering, role lookup
  projects.py   project search, jobs, runs, job counts, CAI links
  server.py     HTTP server and JSON routes
  static/       index.html, app.js, app.css, vendor/bootstrap.min.css
deploy/         CAI Application manifest and launcher
tests/          mock CAI API and pytest tests
```

## Licence

[MIT](LICENSE). Bootstrap is included under its own MIT licence (`src/cml_jobs/static/vendor/bootstrap.LICENSE`).
