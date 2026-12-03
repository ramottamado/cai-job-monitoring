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

fetch("api/config").then(r => r.json()).then(c => {
  $("#host").textContent = (c.host || "CML_HOST not set") + (c.user ? " · signed in as " + c.user : "");
});

// ---- project search ----
let searchTimer, searchSeq = 0, activeProject = null;
async function searchProjects() {
  const seq = ++searchSeq, term = $("#search").value.trim();
  $("#projects").innerHTML = `<li class="muted">Searching...</li>`;
  try {
    const {projects} = await getJSON("api/projects?q=" + encodeURIComponent(term));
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
    const d = await getJSON("api/projects/" + encodeURIComponent(id) + "/jobs");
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
