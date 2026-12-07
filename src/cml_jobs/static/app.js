const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt = (ts) => ts ? new Date(ts).toLocaleString() : "";
const pad2 = (n) => String(n).padStart(2, "0");
const fmtShort = (ts) => { if (!ts) return ""; const d = new Date(ts); if (isNaN(d)) return ts;
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };

// run status -> Bootstrap colour (badges) and hex (SVG graph, legend dots)
const STATUS_VARIANT = {SUCCEEDED: "success", FAILED: "danger", TIMEDOUT: "danger", RUNNING: "primary",
                        STARTING: "primary", SCHEDULING: "primary", PAUSED: "warning"};
const VARIANT_HEX = {success: "#198754", danger: "#dc3545", primary: "#0d6efd", secondary: "#6c757d"};
const NEVER_RUN_HEX = "#dee2e6";
const variant = (s) => STATUS_VARIANT[s] || "secondary";
const statusColor = (s) => s ? VARIANT_HEX[variant(s)] || VARIANT_HEX.secondary : NEVER_RUN_HEX;
const badge = (s) => s ? `<span class="badge rounded-pill text-bg-${variant(s)}">${esc(s)}</span>` : "";
const dot = (color) => `<span class="dot" style="background:${color}"></span>`;
const spinner = (text) => `<div class="d-flex align-items-center gap-2 text-body-secondary p-3">
  <div class="spinner-border spinner-border-sm" role="status"></div>${esc(text)}</div>`;
const alertBox = (msg) => `<div class="alert alert-danger py-2 px-3 mb-0">${esc(msg)}</div>`;
const empty = (msg) => `<div class="text-center text-body-secondary py-4">${msg}</div>`;

function duration(a, b) {
  if (!a) return "";
  const ms = (b ? new Date(b) : new Date()) - new Date(a);
  if (isNaN(ms) || ms < 0) return "";
  const s = Math.round(ms / 1000), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + "h " : "") + (h || m ? m + "m " : "") + (s % 60) + "s" + (b ? "" : " (running)");
}
async function getJSON(url) {
  const r = await fetch(url);
  if (r.status === 401) { document.body.innerHTML = ""; throw new Error("Not signed in"); }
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

const ROLE_VARIANT = {MLAdmin: "text-bg-danger", MLBusinessUser: "text-bg-info", MLUser: "text-bg-secondary"};
getJSON("api/config").then(c => {
  $("#host").textContent = (c.host || "CML_HOST not set") + (c.user ? " · signed in as " + c.user : "");
  if (c.role) {
    const role = $("#role");
    role.textContent = c.role;
    role.className = "badge rounded-pill flex-shrink-0 " + (ROLE_VARIANT[c.role] || "text-bg-secondary");
    role.hidden = false;
  }
}).catch(() => {});

// ---- project search ----
let searchTimer, searchSeq = 0, activeProject = null;
async function searchProjects() {
  const seq = ++searchSeq, term = $("#search").value.trim();
  $("#projects").innerHTML = spinner("Searching...");
  try {
    const {projects} = await getJSON("api/projects?q=" + encodeURIComponent(term));
    if (seq !== searchSeq) return;
    $("#projects").innerHTML = projects.length ? projects.map(p => `
      <button type="button" data-id="${esc(p.id)}"
              class="list-group-item list-group-item-action py-2${p.id === activeProject ? " active" : ""}">
        <div class="d-flex align-items-center gap-2">
          <span class="fw-semibold text-truncate">${esc(p.name)}</span>
          <span class="job-count badge rounded-pill text-bg-secondary ms-auto flex-shrink-0" hidden></span>
        </div>
        <div class="small opacity-75">${esc(p.owner)} · ${esc(p.visibility)}</div>
      </button>`).join("") : `<div class="p-3 text-body-secondary">No projects found.</div>`;
    if (projects.length) loadJobCounts(seq, term);
  } catch (e) {
    if (seq === searchSeq) $("#projects").innerHTML = `<div class="p-2">${alertBox(e.message)}</div>`;
  }
}
// job counts take one CAI call per project, so they are fetched after the list is shown
async function loadJobCounts(seq, term) {
  try {
    const {projects} = await getJSON("api/projects?counts=1&q=" + encodeURIComponent(term));
    if (seq !== searchSeq) return;
    for (const p of projects) {
      const badge = document.querySelector(`#projects [data-id="${CSS.escape(p.id)}"] .job-count`);
      if (!badge || p.job_count == null) continue;
      badge.textContent = p.job_count;
      badge.title = `${p.job_count} job${p.job_count === 1 ? "" : "s"}`;
      badge.hidden = false;
    }
  } catch { /* counts are optional */ }
}
$("#search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(searchProjects, 300); });
$("#projects").addEventListener("click", (e) => {
  const item = e.target.closest("[data-id]");
  if (!item) return;
  document.querySelectorAll("#projects [data-id]").forEach(x => x.classList.toggle("active", x === item));
  loadProject(item.dataset.id);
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
  $("#main").innerHTML = spinner("Loading jobs and job runs...");
  try {
    const d = await getJSON("api/projects/" + encodeURIComponent(id) + "/jobs");
    if (seq !== loadSeq) return;
    data = d;
    render();
  } catch (e) {
    if (seq === loadSeq) $("#main").innerHTML = alertBox(e.message);
  }
}

const card = (headerHtml, bodyHtml, {id = "", flush = false} = {}) => `
  <div class="card shadow-sm mb-4">
    <div class="card-header bg-body d-flex align-items-center gap-2 flex-wrap"${id ? ` id="${id}"` : ""}>${headerHtml}</div>
    <div class="${flush ? "" : "card-body"}">${bodyHtml}</div>
  </div>`;
const count = (n, id = "") => `<span class="badge rounded-pill text-bg-light border"${id ? ` id="${id}"` : ""}>${n}</span>`;

function render() {
  const {project, jobs, runs} = data;
  const statuses = [...new Set(runs.map(r => r.status))].sort();
  $("#main").innerHTML = `
    <div class="mb-4">
      <h2 class="h4 mb-1">${esc(project.name)}${extLink(project.url, "Open project in CAI")}</h2>
      <div class="text-body-secondary small" title="${esc(project.links_note)}">${esc(project.owner)} · ${esc(project.id)}${project.description ? " · " + esc(project.description) : ""}</div>
    </div>

    ${jobs.length ? card(`<span class="h6 mb-0">Job dependencies</span>
        <span class="ms-auto small text-body-secondary">click a job to see its runs</span>`,
      `<div id="deps">${renderDeps(jobs)}</div>`) : ""}

    ${card(`<span class="h6 mb-0">Jobs</span>${count(jobs.length)}`,
      jobs.length ? `<div class="table-responsive"><table class="table table-sm table-hover align-top mb-0 jobs">
      <colgroup><col style="width:15%"><col style="width:24%"><col style="width:12%"><col style="width:9%">
        <col style="width:22%"><col style="width:5%"><col style="width:13%"></colgroup><thead><tr>
      <th>Name</th><th>Script</th><th>Type / Schedule</th><th>Resources</th><th>Runtime</th>
      <th>Runs</th><th>Last run</th></tr></thead><tbody>
      ${jobs.map(j => `<tr>
        <td class="c-name"><a class="job-link link-primary text-decoration-none" data-job="${esc(j.id)}" title="Show runs of this job">${esc(j.name)}</a>
            ${j.paused ? badge("PAUSED") : ""}${j.creator ? `<div class="small text-body-secondary">by ${esc(j.creator)}</div>` : ""}</td>
        <td class="c-script"><div class="clip" title="${esc(j.script)}">${esc(j.script)}</div></td>
        <td class="c-type"><div class="clip">${esc(j.type)}</div>
            ${j.schedule ? `<div class="clip text-body-secondary" title="${esc(j.schedule)}">${esc(j.schedule)}</div>` : ""}
            ${j.parent_id ? `<div class="clip text-body-secondary" title="after ${esc(jobName(j.parent_id))}">after ${esc(jobName(j.parent_id))}</div>` : ""}</td>
        <td><div class="clip">${esc(j.cpu)} vCPU</div><div class="clip">${esc(j.memory)} GB</div>${j.gpu ? `<div class="clip">${esc(j.gpu)} GPU</div>` : ""}</td>
        <td class="c-runtime" title="${esc(j.runtime)}">${runtimeCell(j.runtime)}</td>
        <td>${j.run_count}</td>
        <td class="c-last">${j.last_status ? badge(j.last_status) + `<div class="clip small text-body-secondary mt-1" title="${fmt(j.last_run_at)}">${fmtShort(j.last_run_at)}</div>` : `<span class="text-body-secondary">never run</span>`}</td>
      </tr>`).join("")}</tbody></table></div>` : empty("No jobs in this project."), {flush: true})}

    ${card(`<span class="h6 mb-0">Job runs</span>${count("", "runcount")}
      <div class="ms-auto d-flex gap-2">
        <select id="f-job" class="form-select form-select-sm w-auto"><option value="">All jobs</option>
          ${jobs.map(j => `<option value="${esc(j.id)}">${esc(j.name)}</option>`).join("")}</select>
        <select id="f-status" class="form-select form-select-sm w-auto"><option value="">All statuses</option>
          ${statuses.map(s => `<option>${esc(s)}</option>`).join("")}</select>
      </div>`, `<div id="runs"></div>`, {id: "runs-head", flush: true})}`;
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
  if (!rt) return `<span class="text-body-secondary">—</span>`;
  const i = rt.lastIndexOf("/");
  return i < 0 ? `<div class="rt">${esc(rt)}</div>`
    : `<div class="rt">${esc(rt.slice(i + 1))}</div><div class="clip repo text-body-secondary">${esc(rt.slice(0, i))}</div>`;
}

const EXT_ICON = `<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6">
  <path d="M9 2.5h4.5V7"/><path d="M13.5 2.5 7 9"/><path d="M11.5 9.5v3.5a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1H7"/></svg>`;
const extLink = (url, title) => url ? `<a class="link-secondary ms-2 align-text-top" href="${esc(url)}" target="_blank" rel="noopener" title="${esc(title)}">${EXT_ICON}</a>` : "";

const jobName = (id) => (data.jobs.find(j => j.id === id) || {}).name || id;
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
  const chips = (list) => `<div class="d-flex flex-wrap gap-2 mt-2">${list.map(j => `
      <button type="button" class="btn btn-sm btn-outline-secondary rounded-pill job-link" data-job="${esc(j.id)}"
        title="${esc(j.type)}${j.schedule ? " · " + esc(j.schedule) : ""}">${dot(statusColor(j.last_status))}${esc(j.name)}${j.paused ? " (paused)" : ""}</button>`).join("")}</div>`;

  if (!linked.length)
    return `<div class="text-body-secondary">No dependencies: all ${jobs.length} job(s) run independently.</div>${chips(jobs)}`;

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
      <text x="14" y="21" font-size="13" font-weight="600" fill="var(--bs-body-color)">${esc(trunc(j.name, 23))}</text>
      <text x="14" y="38" font-size="11" fill="var(--bs-secondary-color)">${esc(trunc(sub, 29))}</text>
    </g>`;
  }).join("");

  const legendItem = (color, label) => `<span>${dot(color)}${label}</span>`;
  return `<div class="graph-wrap border rounded"><svg width="${width}" height="${height}" font-family="var(--bs-font-sans-serif)">
      <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
        <path d="M0,0 L10,5 L0,10 z" fill="#adb5bd"/></marker></defs>
      ${edges}${nodes}</svg></div>
    <div class="legend d-flex flex-wrap gap-3 small text-body-secondary mt-2">
      <span>Arrow = the next job runs after the previous one completes. Colour = last run status:</span>
      ${legendItem(VARIANT_HEX.success, "succeeded")}${legendItem(VARIANT_HEX.danger, "failed / timed out")}
      ${legendItem(VARIANT_HEX.primary, "running")}${legendItem(VARIANT_HEX.secondary, "stopped / other")}
      ${legendItem(NEVER_RUN_HEX, "never run")}</div>
    ${standalone.length ? `<div class="small text-body-secondary mt-3">Jobs without dependencies (${standalone.length}):</div>${chips(standalone)}` : ""}`;
}

function highlightJob(id) {
  document.querySelectorAll("#deps .node").forEach(n => n.classList.toggle("sel", n.dataset.job === id));
  document.querySelectorAll("#deps .edge").forEach(e => e.classList.toggle("sel", !!id && (e.dataset.from === id || e.dataset.to === id)));
}

function renderRuns() {
  const job = $("#f-job").value, status = $("#f-status").value;
  highlightJob(job);
  const rows = data.runs.filter(r => (!job || r.job_id === job) && (!status || r.status === status));
  $("#runcount").textContent = `${rows.length}${rows.length !== data.runs.length ? " of " + data.runs.length : ""}`;
  $("#runs").innerHTML = rows.length ? `<div class="table-responsive"><table class="table table-sm table-hover align-top mb-0"><thead><tr>
    <th>Run ID</th><th>Job</th><th>Status</th><th>Created</th><th>Started</th><th>Finished</th>
    <th>Duration</th><th>By</th><th>Arguments</th></tr></thead><tbody>
    ${rows.map(r => `<tr>
      <td><a class="link-primary" href="${esc(r.url)}" target="_blank" rel="noopener" title="${r.url_from_usage ? "Open job run in CAI" : "Open job run in CAI (link guessed: run not found in usage API)"}">${esc(r.id)}</a></td><td>${esc(r.job_name)}</td><td>${badge(r.status)}</td>
      <td>${fmt(r.created_at)}</td><td>${fmt(r.running_at)}</td><td>${fmt(r.finished_at)}</td>
      <td>${duration(r.running_at, r.finished_at)}</td><td>${esc(r.creator)}</td>
      <td class="wrap text-body-secondary">${esc(r.arguments)}</td></tr>`).join("")}
    </tbody></table></div>` : empty("No job runs.");
}
