/* Activity Monitor dashboard — vanilla JS single-page app. */
"use strict";

const COLORS = { productive: "#2f9e44", unproductive: "#e03131", neutral: "#868e96", idle: "#fab005" };
const REFRESH_MS = 30_000;

const state = {
  token: localStorage.getItem("am_token"),
  user: null,
  date: todayStr(),
  charts: [],
  timer: null,
};

// ------------------------------------------------------------------ helpers
const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isManager = () => state.user && ["admin", "manager"].includes(state.user.role);
const isAdmin = () => state.user && state.user.role === "admin";

function todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function shiftDate(str, days) {
  const d = new Date(str + "T12:00:00");
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
const tzOffset = (dateStr) => new Date(dateStr + "T00:00:00").getTimezoneOffset();
const dayQS = () => `date=${state.date}&tz_offset=${tzOffset(state.date)}`;

function fmtDur(sec) {
  sec = Math.round(sec || 0);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m`;
  return `${sec}s`;
}
const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—");
function fmtAgo(iso) {
  if (!iso) return "never";
  const s = Math.round((Date.now() - new Date(iso)) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
const badge = (status) => `<span class="badge ${esc(status)}">${esc(status)}</span>`;
const dot = (cat) => `<span class="dot ${esc(cat)}"></span>`;
const prodBar = (pct) => `<div style="display:flex;gap:8px;align-items:center"><div class="bar"><span style="width:${Math.min(100, pct)}%"></span></div>${pct}%</div>`;

function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), 3000);
}

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (res.status === 401 && path !== "/api/auth/login") { logout(); throw new Error("Session expired"); }
  if (!res.ok) {
    const d = data?.detail;
    throw new Error(Array.isArray(d) ? d.map((x) => `${x.loc?.at(-1)}: ${x.msg}`).join("; ") : d || `HTTP ${res.status}`);
  }
  return data;
}

function chart(canvas, config) {
  if (!window.Chart) { canvas.parentElement.innerHTML = '<p class="muted">Charts unavailable (offline).</p>'; return; }
  state.charts.push(new Chart(canvas, config));
}
function destroyCharts() {
  state.charts.forEach((c) => c.destroy());
  state.charts = [];
}
function resetView() {
  destroyCharts();
  clearTimeout(state.timer);
  state.timer = null;
  state.viewId = (state.viewId || 0) + 1;   // invalidates refreshes of the previous page
}
/** Re-render the current page every 30 s while looking at today. */
function autoRefresh(fn) {
  clearTimeout(state.timer);
  if (state.date !== todayStr()) return;
  const viewId = state.viewId;
  state.timer = setTimeout(async () => {
    if (viewId !== state.viewId || !$("#modal").classList.contains("hidden")) return autoRefresh(fn);
    const y = window.scrollY;
    destroyCharts();
    try { await fn(); window.scrollTo(0, y); } catch { autoRefresh(fn); }
  }, REFRESH_MS);
}

// ------------------------------------------------------------------ auth
async function login(e) {
  e.preventDefault();
  const f = new FormData(e.target);
  $("#login-error").textContent = "";
  try {
    const data = await api("/api/auth/login", { method: "POST", body: { email: f.get("email"), password: f.get("password") } });
    state.token = data.token;
    state.user = data.user;
    localStorage.setItem("am_token", data.token);
    showApp();
  } catch (err) {
    $("#login-error").textContent = err.message;
  }
}
function logout() {
  resetView();
  clearInterval(state.badgeTimer);
  state.token = null;
  state.user = null;
  localStorage.removeItem("am_token");
  $("#app-view").classList.add("hidden");
  $("#login-view").classList.remove("hidden");
}
function showApp() {
  $("#login-view").classList.add("hidden");
  $("#app-view").classList.remove("hidden");
  $("#whoami").textContent = `${state.user.name} (${state.user.role})`;
  document.querySelectorAll("[data-manager]").forEach((a) => a.classList.toggle("hidden", !isManager()));
  document.querySelectorAll("[data-employee]").forEach((a) => a.classList.toggle("hidden", isManager()));
  if (!location.hash || location.hash === "#/") location.hash = isManager() ? "#/overview" : "#/me";
  else route();
  if (isManager()) { refreshAlertBadge(); clearInterval(state.badgeTimer); state.badgeTimer = setInterval(refreshAlertBadge, 60_000); }
}

async function refreshAlertBadge() {
  if (!isManager()) return;
  try {
    const { unread } = await api("/api/alerts/count");
    const b = $("#alert-badge");
    b.textContent = unread > 99 ? "99+" : unread;
    b.classList.toggle("hidden", !unread);
  } catch { /* ignore */ }
}

// ------------------------------------------------------------------ router
const routes = {
  overview: { title: "Team overview", date: true, manager: true, render: renderOverview },
  me: { title: "My activity", date: true, render: () => renderEmployee(state.user.id) },
  employee: { title: "Employee activity", date: true, render: (id) => renderEmployee(Number(id)) },
  alerts: { title: "Alerts", manager: true, render: renderAlerts },
  employees: { title: "Employees", manager: true, render: renderEmployees },
  categories: { title: "Productivity rules", manager: true, render: renderCategories },
  reports: { title: "Reports", manager: true, render: renderReports },
  settings: { title: "Settings", render: renderSettings },
};

function route() {
  if (!state.user) return;
  resetView();
  const [name, param] = location.hash.replace(/^#\//, "").split("/");
  let r = routes[name];
  if (!r || (r.manager && !isManager())) { location.hash = isManager() ? "#/overview" : "#/me"; return; }
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === name));
  $("#page-title").textContent = r.title;
  $(".topbar-actions").classList.toggle("hidden", !r.date);
  $("#date-picker").value = state.date;
  $("#content").innerHTML = '<p class="muted">Loading…</p>';
  Promise.resolve(r.render(param)).catch((err) => {
    $("#content").innerHTML = `<div class="card error">${esc(err.message)}</div>`;
  });
}

// ------------------------------------------------------------------ overview
async function renderOverview() {
  const [d, alerts] = await Promise.all([api(`/api/overview?${dayQS()}`), api("/api/alerts?unread_only=true&limit=5")]);
  const t = d.totals;
  if (d.scope) $("#page-title").textContent = `Team overview — ${d.scope}`;
  const neutral = d.employees.reduce((a, e) => a + e.active_seconds - e.productive_seconds - e.unproductive_seconds, 0);
  const prod = d.employees.reduce((a, e) => a + e.productive_seconds, 0);
  const unprod = d.employees.reduce((a, e) => a + e.unproductive_seconds, 0);

  $("#content").innerHTML = `
    ${alerts.length ? `<div class="banner">
      <strong>${alerts.length === 5 ? "5+" : alerts.length} new alert${alerts.length > 1 ? "s" : ""}</strong> · <a href="#/alerts">view all</a>
      <ul style="margin:6px 0 0;padding-left:18px">${alerts.map((a) => `<li><span class="kind ${esc(a.kind)}">${esc(a.kind_label)}</span> ${esc(a.message)} <span class="muted small">${fmtAgo(a.created_at)}</span></li>`).join("")}</ul>
    </div>` : ""}
    <div class="grid stats">
      ${stat("Employees", t.employees)}
      ${stat("Online now", `<span style="color:${COLORS.productive}">${t.online}</span>`)}
      ${stat("Idle now", `<span style="color:#e67700">${t.idle}</span>`)}
      ${stat("Offline", t.offline)}
      ${stat("Team active time", fmtDur(t.active_seconds))}
      ${stat("Avg per employee", fmtDur(t.avg_active_seconds))}
      ${stat("Team productivity", `${t.productivity_pct}%`)}
    </div>
    <div class="card" style="margin-bottom:14px">
      <h3>Employees</h3>
      ${d.employees.length ? `
      <div class="table-wrap"><table>
        <thead><tr><th>Employee</th><th>Status</th><th>Current activity</th><th>First / last</th>
          <th>Active</th><th>Idle</th><th>Productivity</th></tr></thead>
        <tbody>${d.employees.map((e) => `
          <tr class="clickable" data-id="${e.id}">
            <td><strong>${esc(e.name)}</strong><div class="muted small">${esc(e.team || e.email)}</div></td>
            <td>${badge(e.status)}<div class="muted small">${e.status === "offline" ? "seen " + fmtAgo(e.last_seen) : esc(e.hostname || "")}</div></td>
            <td class="title-cell">${e.current_app ? `<strong>${esc(e.current_app)}</strong><div class="muted small">${esc(e.current_title || "")}</div>` : '<span class="muted">—</span>'}</td>
            <td>${fmtTime(e.first_activity)} – ${fmtTime(e.last_activity)}</td>
            <td>${fmtDur(e.active_seconds)}</td>
            <td>${fmtDur(e.idle_seconds)}</td>
            <td>${prodBar(e.productivity_pct)}</td>
          </tr>`).join("")}
        </tbody></table></div>` : `<div class="empty">No employees yet. Add them on the <a href="#/employees">Employees</a> page, then install the agent on their PCs.</div>`}
    </div>
    <div class="grid half">
      <div class="card"><h3>Top applications (team)</h3><div class="chart-box"><canvas id="c-apps"></canvas></div></div>
      <div class="card"><h3>How team time was spent</h3><div class="chart-box"><canvas id="c-split"></canvas></div></div>
    </div>`;

  document.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", () => (location.hash = `#/employee/${tr.dataset.id}`)));

  const useHours = (d.top_apps[0]?.seconds || 0) >= 2 * 3600;
  const unit = useHours ? 3600 : 60;
  chart($("#c-apps"), {
    type: "bar",
    data: {
      labels: d.top_apps.map((a) => a.app),
      datasets: [{ data: d.top_apps.map((a) => +(a.seconds / unit).toFixed(1)), backgroundColor: d.top_apps.map((a) => COLORS[a.category]) }],
    },
    options: { indexAxis: "y", maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { title: { display: true, text: useHours ? "hours" : "minutes" } } } },
  });
  splitChart($("#c-split"), prod, unprod, neutral, d.employees.reduce((a, e) => a + e.idle_seconds, 0));
  autoRefresh(renderOverview);
}

const stat = (label, value) => `<div class="card stat"><div class="label">${label}</div><div class="value">${value}</div></div>`;

function splitChart(canvas, prod, unprod, neutral, idle) {
  chart(canvas, {
    type: "doughnut",
    data: {
      labels: ["Productive", "Unproductive", "Neutral", "Idle"],
      datasets: [{ data: [prod, unprod, neutral, idle].map((s) => +(s / 3600).toFixed(2)), backgroundColor: [COLORS.productive, COLORS.unproductive, COLORS.neutral, COLORS.idle] }],
    },
    options: { maintainAspectRatio: false, plugins: { tooltip: { callbacks: { label: (c) => `${c.label}: ${c.parsed} h` } } } },
  });
}

// ------------------------------------------------------------------ employee detail
async function renderEmployee(id) {
  const [s, timeline, shots] = await Promise.all([
    api(`/api/employees/${id}/summary?${dayQS()}`),
    api(`/api/employees/${id}/timeline?${dayQS()}`),
    api(`/api/employees/${id}/screenshots?${dayQS()}`),
  ]);
  const e = s.employee, live = s.live;
  if (id !== state.user.id) $("#page-title").textContent = e.name;

  $("#content").innerHTML = `
    <div class="card" style="margin-bottom:14px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:12px">
      <div>
        <h3 style="margin:0">${esc(e.name)} ${badge(live.status)}</h3>
        <div class="muted small">${esc(e.email)}${e.team ? " · " + esc(e.team) : ""} · devices: ${e.devices.map((d) => esc(d.hostname)).join(", ") || "none (agent not installed)"}</div>
      </div>
      <div class="title-cell" style="text-align:right">
        ${live.current_app ? `<div class="muted small">Now using</div><strong>${esc(live.current_app)}</strong><div class="muted small">${esc(live.current_title || "")}</div>`
                           : `<div class="muted small">Last seen ${fmtAgo(live.last_seen)}</div>`}
      </div>
    </div>
    <div class="grid stats">
      ${stat("Active time", fmtDur(s.active_seconds))}
      ${stat("Idle time", fmtDur(s.idle_seconds))}
      ${stat("Productive", `<span style="color:${COLORS.productive}">${fmtDur(s.productive_seconds)}</span>`)}
      ${stat("Unproductive", `<span style="color:${COLORS.unproductive}">${fmtDur(s.unproductive_seconds)}</span>`)}
      ${stat("Productivity", `${s.productivity_pct}%`)}
      ${stat("Start – end", `${fmtTime(s.first_activity)} – ${fmtTime(s.last_activity)}`)}
    </div>
    <div class="grid two-col">
      <div class="card"><h3>Activity by hour</h3><div class="chart-box"><canvas id="c-hourly"></canvas></div></div>
      <div class="card"><h3>Time split</h3><div class="chart-box"><canvas id="c-split"></canvas></div></div>
    </div>
    <div class="grid half">
      <div class="card"><h3>Top applications</h3>${usageTable(s.top_apps, false)}</div>
      <div class="card"><h3>Top windows &amp; websites</h3>${usageTable(s.top_titles, true)}</div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <div style="display:flex;justify-content:space-between;align-items:center">
        <h3>Timeline</h3>
        <label class="check small"><input type="checkbox" id="hide-idle"> Hide idle</label>
      </div>
      <div class="table-wrap" style="max-height:480px;overflow-y:auto">
        ${timeline.length ? `<table id="timeline"><thead><tr><th>Time</th><th>Duration</th><th>Application</th><th>Window / website</th></tr></thead><tbody>
          ${timeline.map((t) => `<tr data-idle="${t.idle}"><td>${fmtTime(t.start)} – ${fmtTime(t.end)}</td><td>${fmtDur(t.seconds)}</td>
            <td>${dot(t.category)}${esc(t.app)}</td><td class="title-cell" title="${esc(t.title)}">${esc(t.title) || '<span class="muted">—</span>'}</td></tr>`).join("")}
        </tbody></table>` : '<div class="empty">No activity recorded for this day.</div>'}
      </div>
    </div>
    <div class="card">
      <h3>Screenshots (${shots.length})</h3>
      ${shots.length ? `<div class="shots">${shots.map((sh) => `
        <div class="shot" data-src="/api/screenshots/${sh.id}/image?token=${encodeURIComponent(state.token)}" data-time="${esc(sh.taken_at)}">
          <img loading="lazy" src="/api/screenshots/${sh.id}/image?token=${encodeURIComponent(state.token)}" alt="screenshot">
          <div>${fmtTime(sh.taken_at)}</div></div>`).join("")}</div>`
        : '<div class="empty">No screenshots for this day.</div>'}
    </div>`;

  $("#hide-idle")?.addEventListener("change", (ev) => {
    document.querySelectorAll('#timeline tr[data-idle="true"]').forEach((tr) => tr.classList.toggle("hidden", ev.target.checked));
  });
  document.querySelectorAll(".shot").forEach((el) => el.addEventListener("click", () => openImage(el.dataset.src, el.dataset.time)));

  chart($("#c-hourly"), {
    type: "bar",
    data: {
      labels: s.hourly.map((h) => `${String(h.hour).padStart(2, "0")}:00`),
      datasets: ["productive", "unproductive", "neutral", "idle"].map((k) => ({
        label: k[0].toUpperCase() + k.slice(1), data: s.hourly.map((h) => +(h[k] / 60).toFixed(1)), backgroundColor: COLORS[k],
      })),
    },
    options: { maintainAspectRatio: false, scales: { x: { stacked: true }, y: { stacked: true, max: 60, title: { display: true, text: "minutes" } } } },
  });
  splitChart($("#c-split"), s.productive_seconds, s.unproductive_seconds, s.neutral_seconds, s.idle_seconds);
  autoRefresh(() => renderEmployee(id));
}

function usageTable(rows, withTitle) {
  if (!rows.length) return '<div class="empty">No data.</div>';
  return `<div class="table-wrap"><table><tbody>${rows.map((r) => `
    <tr><td class="title-cell" title="${esc(withTitle ? r.title : r.app)}">${dot(r.category)}${esc(withTitle ? r.title : r.app)}
      ${withTitle ? `<div class="muted small">${esc(r.app)}</div>` : ""}</td>
      <td style="text-align:right;white-space:nowrap">${fmtDur(r.seconds)}</td></tr>`).join("")}</tbody></table></div>`;
}

function openImage(src, time) {
  const m = $("#modal");
  m.querySelector(".modal-body").innerHTML = `<img src="${esc(src)}" alt="screenshot"><div class="caption">${esc(new Date(time).toLocaleString())} — click anywhere to close</div>`;
  m.classList.remove("hidden");
}

// ------------------------------------------------------------------ alerts
async function renderAlerts() {
  const filter = state.alertFilter || "unread";
  const alerts = await api(`/api/alerts?unread_only=${filter === "unread"}&limit=300`);
  $("#content").innerHTML = `
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px">
        <div class="form-row">
          <select id="alert-filter"><option value="unread" ${filter === "unread" ? "selected" : ""}>Unread</option>
            <option value="all" ${filter === "all" ? "selected" : ""}>All (last 300)</option></select>
        </div>
        <button class="btn small" id="read-all">Mark all as read</button>
      </div>
      ${alerts.length ? `<div class="table-wrap"><table>
        <thead><tr><th>When</th><th>Type</th><th>Employee</th><th>Details</th><th></th></tr></thead>
        <tbody>${alerts.map((a) => `
          <tr class="alert-row ${a.is_read ? "" : "unread"}">
            <td style="white-space:nowrap">${esc(new Date(a.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" }))}</td>
            <td><span class="kind ${esc(a.kind)}">${esc(a.kind_label)}</span></td>
            <td><a href="#/employee/${a.user_id}">${esc(a.user_name)}</a></td>
            <td>${esc(a.message)}</td>
            <td>${a.is_read ? "" : `<button class="btn small" data-read="${a.id}">Mark read</button>`}</td>
          </tr>`).join("")}</tbody></table></div>`
        : `<div class="empty">${filter === "unread" ? "No unread alerts. 🎉" : "No alerts yet."}</div>`}
      <p class="muted small">Alert rules and thresholds are set under <a href="#/settings">Settings</a>. Checked every minute.</p>
    </div>`;

  $("#alert-filter").addEventListener("change", (e) => { state.alertFilter = e.target.value; renderAlerts(); });
  $("#read-all").addEventListener("click", async () => {
    await api("/api/alerts/read-all", { method: "POST" }); refreshAlertBadge(); renderAlerts();
  });
  document.querySelectorAll("[data-read]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/alerts/${b.dataset.read}/read`, { method: "POST" }); refreshAlertBadge(); renderAlerts();
  }));
  refreshAlertBadge();
  autoRefresh(renderAlerts);
}

// ------------------------------------------------------------------ employee management
async function renderEmployees() {
  const [users, teams] = await Promise.all([api("/api/employees"), api("/api/teams")]);
  const roleOpts = isAdmin() ? ["employee", "manager", "admin"] : ["employee"];
  const fixedTeam = state.user.role === "manager" && state.user.team;
  $("#content").innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <h3>Add employee</h3>
      <form id="add-emp" class="form-row">
        <label>Full name <input name="name" required></label>
        <label>Email <input name="email" type="email" required></label>
        <label>Temporary password <input name="password" type="text" minlength="8" required></label>
        <label>Team <input name="team" list="team-list" ${fixedTeam ? `value="${esc(fixedTeam)}" disabled` : ""}></label>
        <datalist id="team-list">${teams.map((t) => `<option value="${esc(t)}">`).join("")}</datalist>
        <label>Role <select name="role">${roleOpts.map((r) => `<option>${r}</option>`).join("")}</select></label>
        <button class="btn primary">Add</button>
      </form>
      <p class="muted small">The employee uses this email and password once on their PC to register the monitoring agent, and can also sign in here to see their own activity.
      A <strong>manager with a team</strong> sees only that team; a manager without a team sees everyone.</p>
    </div>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Team</th><th>Status</th><th>Devices</th><th></th></tr></thead>
      <tbody>${users.map((u) => `
        <tr>
          <td><a href="#/employee/${u.id}">${esc(u.name)}</a>${u.is_active ? "" : ' <span class="badge offline">disabled</span>'}</td>
          <td>${esc(u.email)}</td><td>${esc(u.role)}</td><td>${esc(u.team || "—")}</td>
          <td>${badge(u.status)}</td>
          <td>${u.devices.map((d) => `${esc(d.hostname)} <span class="muted small">${d.agent_version ? "v" + esc(d.agent_version) : ""} · ${fmtAgo(d.last_seen)}</span>
              <a href="#" class="small" data-act="rmdev" data-id="${d.id}" title="Remove device">✕</a>`).join("<br>") || '<span class="muted">not installed</span>'}</td>
          <td style="white-space:nowrap">
            ${u.id === state.user.id || (!isAdmin() && u.role !== "employee") ? "" : `
              ${fixedTeam ? "" : `<button class="btn small" data-act="team" data-id="${u.id}" data-team="${esc(u.team || "")}">Team</button>`}
              <button class="btn small" data-act="pw" data-id="${u.id}">Reset password</button>
              <button class="btn small" data-act="toggle" data-id="${u.id}" data-active="${u.is_active}">${u.is_active ? "Disable" : "Enable"}</button>
              ${isAdmin() ? `<button class="btn small danger" data-act="del" data-id="${u.id}" data-name="${esc(u.name)}">Delete</button>` : ""}`}
          </td>
        </tr>`).join("")}
      </tbody></table></div></div>`;

  $("#add-emp").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = Object.fromEntries(new FormData(ev.target));
    try { await api("/api/employees", { method: "POST", body }); toast("Employee added"); renderEmployees(); }
    catch (err) { toast(err.message, true); }
  });

  document.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", async (ev) => {
    ev.preventDefault();
    const { act, id } = b.dataset;
    try {
      if (act === "pw") {
        const pw = prompt("New password (min 8 characters):");
        if (!pw) return;
        await api(`/api/employees/${id}`, { method: "PATCH", body: { password: pw } });
        toast("Password updated");
      } else if (act === "team") {
        const team = prompt("Team name:", b.dataset.team);
        if (team === null) return;
        await api(`/api/employees/${id}`, { method: "PATCH", body: { team } });
      } else if (act === "toggle") {
        await api(`/api/employees/${id}`, { method: "PATCH", body: { is_active: b.dataset.active !== "true" } });
      } else if (act === "del") {
        if (!confirm(`Delete ${b.dataset.name} and ALL their activity data?`)) return;
        await api(`/api/employees/${id}`, { method: "DELETE" });
        toast("Deleted");
      } else if (act === "rmdev") {
        if (!confirm("Remove this device? Its agent will stop being able to send data (history is kept).")) return;
        await api(`/api/devices/${id}`, { method: "DELETE" });
      }
      renderEmployees();
    } catch (err) { toast(err.message, true); }
  }));
}

// ------------------------------------------------------------------ categories
async function renderCategories() {
  const rules = await api("/api/categories");
  $("#content").innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <h3>Add rule</h3>
      <form id="add-rule" class="form-row">
        <label>Text to match <input name="pattern" placeholder="e.g. youtube or excel.exe" required></label>
        <label>Match in <select name="match_field"><option value="any">App or window title</option><option value="app">App name only</option><option value="title">Window title only</option></select></label>
        <label>Category <select name="category"><option>productive</option><option>unproductive</option><option>neutral</option></select></label>
        <button class="btn primary">Add rule</button>
      </form>
      <p class="muted small">Rules apply to past and future data. Window-title rules win over app rules, so "youtube" (title) beats a browser being neutral. Anything unmatched is neutral.</p>
    </div>
    <div class="card"><table>
      <thead><tr><th>Text</th><th>Match in</th><th>Category</th><th></th></tr></thead>
      <tbody>${rules.map((r) => `<tr><td>${esc(r.pattern)}</td><td>${esc(r.match_field)}</td><td>${dot(r.category)}${esc(r.category)}</td>
        <td><button class="btn small danger" data-del="${r.id}">Remove</button></td></tr>`).join("")}</tbody>
    </table></div>`;

  $("#add-rule").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("/api/categories", { method: "POST", body: Object.fromEntries(new FormData(ev.target)) }); renderCategories(); }
    catch (err) { toast(err.message, true); }
  });
  document.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/api/categories/${b.dataset.del}`, { method: "DELETE" }); renderCategories(); }
    catch (err) { toast(err.message, true); }
  }));
}

// ------------------------------------------------------------------ reports
function renderReports() {
  const to = todayStr(), from = shiftDate(to, -6);
  $("#content").innerHTML = `
    <div class="card">
      <h3>Daily activity report (CSV / Excel)</h3>
      <p class="muted">One row per employee per day: active, idle, productive and unproductive hours, productivity %, first and last activity.</p>
      <form id="report" class="form-row" style="max-width:600px">
        <label>From <input type="date" name="from" value="${from}" required></label>
        <label>To <input type="date" name="to" value="${to}" required></label>
        <button class="btn primary">Download CSV</button>
      </form>
    </div>`;
  $("#report").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const qs = new URLSearchParams({ date_from: f.get("from"), date_to: f.get("to"), tz_offset: tzOffset(f.get("from")), token: state.token });
    window.location.href = `/api/reports/daily.csv?${qs}`;
  });
}

// ------------------------------------------------------------------ settings
const SETTING_FIELDS = [
  { section: "Monitoring" },
  { key: "screenshots_enabled", type: "bool", label: "Capture screenshots (skipped while idle)" },
  { key: "screenshot_interval_min", type: "int", label: "Screenshot every (minutes)", min: 1, max: 240 },
  { key: "idle_threshold_sec", type: "int", label: "Idle after no input for (seconds)", min: 30, max: 3600 },
  { key: "retention_days", type: "int", label: "Delete data older than (days)", min: 1, max: 3650 },
  { section: "Working hours" },
  { key: "timezone", type: "text", label: "Company time zone (empty = server clock)", placeholder: "e.g. Asia/Karachi", list: "tz-list" },
  { key: "work_start", type: "time", label: "Work starts" },
  { key: "work_end", type: "time", label: "Work ends" },
  { key: "work_days", type: "days", label: "Work days" },
  { section: "Alerts" },
  { key: "alerts_enabled", type: "bool", label: "Create alerts" },
  { key: "alert_idle_min", type: "int", label: "Idle longer than (minutes)", min: 1, max: 600 },
  { key: "alert_offline_min", type: "int", label: "Agent stopped for (minutes)", min: 1, max: 600 },
  { key: "alert_late_min", type: "int", label: "No activity this long after start (minutes)", min: 0, max: 600 },
  { key: "alert_unproductive_min", type: "int", label: "Unproductive time per day over (minutes)", min: 1, max: 1440 },
  { section: "Email alerts" },
  { key: "email_alerts_enabled", type: "bool", label: "Email new alerts" },
  { key: "alert_emails", type: "text", label: "Send to (comma-separated)", placeholder: "manager@company.com" },
  { key: "smtp_host", type: "text", label: "SMTP server", placeholder: "smtp.office365.com" },
  { key: "smtp_port", type: "int", label: "SMTP port (587 or 465)", min: 1, max: 65535 },
  { key: "smtp_user", type: "text", label: "SMTP username" },
  { key: "smtp_password", type: "password", label: "SMTP password" },
  { key: "smtp_from", type: "text", label: "From address (optional)" },
  { key: "smtp_tls", type: "bool", label: "Use STARTTLS (port 587)" },
];
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function settingInput(f, s, ro) {
  const v = s[f.key];
  if (f.type === "bool") return `<label class="check"><input type="checkbox" name="${f.key}" ${v ? "checked" : ""} ${ro}> ${f.label}</label>`;
  if (f.type === "days") {
    const on = String(v).split(",");
    return `<label>${f.label}<span style="display:flex;gap:8px;flex-wrap:wrap;color:var(--text)">${WEEKDAYS.map((d, i) =>
      `<span><input type="checkbox" name="day" value="${i + 1}" ${on.includes(String(i + 1)) ? "checked" : ""} ${ro}> ${d}</span>`).join("")}</span></label>`;
  }
  if (f.type === "password") {
    return `<label>${f.label} <input type="password" name="${f.key}" autocomplete="new-password"
      placeholder="${s.smtp_password_set ? "saved — leave empty to keep" : ""}" ${ro}></label>`;
  }
  const type = f.type === "int" ? "number" : f.type === "time" ? "time" : "text";
  const extra = (f.type === "int" ? `min="${f.min}" max="${f.max}" required` : "") + (f.list ? ` list="${f.list}"` : "");
  return `<label>${f.label} <input type="${type}" name="${f.key}" value="${esc(v)}" ${extra} placeholder="${esc(f.placeholder || "")}" ${ro}></label>`;
}

async function renderSettings() {
  const [s, dl] = isManager()
    ? await Promise.all([api("/api/settings"), api("/api/agent/download/info")])
    : [null, await api("/api/agent/download/info")];
  const ro = isAdmin() ? "" : "disabled";

  let groups = "", open = false;
  for (const f of SETTING_FIELDS) {
    if (f.section) { groups += `${open ? "</div>" : ""}<div class="section-title">${f.section}</div><div class="settings-grid">`; open = true; }
    else groups += settingInput(f, s || {}, ro);
  }
  if (open) groups += "</div>";

  const downloadUrl = `/api/agent/download?token=${encodeURIComponent(state.token)}`;
  $("#content").innerHTML = `
    ${s ? `<div class="card" style="margin-bottom:14px">
      <h3>System settings</h3>
      ${isAdmin() ? "" : '<p class="muted small">Only an admin can change these.</p>'}
      <form id="settings">
        ${groups}
        <datalist id="tz-list">${(Intl.supportedValuesOf ? Intl.supportedValuesOf("timeZone") : []).map((z) => `<option value="${z}">`).join("")}</datalist>
        <p class="muted small" style="margin-top:10px">
          Work hours and alerts use <strong>${esc(s.timezone || "the server clock")}</strong>: it is now <strong>${esc(s.company_time)}</strong> there
          (server clock ${esc(s.server_time)}, your computer ${esc(new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))}).
          ${!s.timezone ? `Your time zone looks like <a href="#" id="use-my-tz">${esc(Intl.DateTimeFormat().resolvedOptions().timeZone)}</a> — click to use it.` : ""}
        </p>
        ${isAdmin() ? `<div style="display:flex;gap:8px;margin-top:16px">
          <button class="btn primary">Save settings</button>
          <button type="button" class="btn" id="test-email">Send test email</button></div>` : ""}
      </form>
      <p class="muted small">Agents pick up monitoring changes within a minute. Alerts are checked every minute.</p>
    </div>` : ""}
    <div class="card" style="margin-bottom:14px">
      <h3>Install the agent on a PC</h3>
      ${dl.available ? `
        <ol>
          <li><a class="btn primary small" href="${downloadUrl}">Download ActivityMonitorAgent.exe</a>
            <span class="muted small">(${(dl.size / 1048576).toFixed(1)} MB, no Python needed)</span></li>
          <li>Run it on the employee's PC. A window asks for the server address
            <code>${esc(location.origin)}</code>, the employee's email and password.</li>
          <li>Done — it runs in the background (icon near the clock) and starts automatically at every login.</li>
        </ol>`
      : `<p class="muted">${isManager() ? "The installer hasn't been built yet. On the server, run <code>agent\\build_agent.bat</code>, then refresh this page." : "Ask your manager for the agent installer."}</p>
        ${isManager() ? `<p class="muted small">Or with Python on the PC: <code>pip install -r requirements.txt</code> then <code>python agent.py</code> in the agent folder.</p>` : ""}`}
      ${location.protocol === "https:" ? `<p class="muted small">This server uses HTTPS. If its certificate is self-signed, copy <code>backend\\certs\\cert.pem</code> next to the agent as <code>server_cert.pem</code>.</p>` : ""}
    </div>
    <div class="card">
      <h3>Change my password</h3>
      <form id="pw" class="form-stack">
        <label>Current password <input type="password" name="current_password" required autocomplete="current-password"></label>
        <label>New password (min 8) <input type="password" name="new_password" minlength="8" required autocomplete="new-password"></label>
        <button class="btn primary" style="align-self:flex-start">Change password</button>
      </form>
    </div>`;

  $("#settings")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target, body = {};
    for (const f of SETTING_FIELDS) {
      if (!f.key) continue;
      const el = form.elements[f.key];
      if (f.type === "bool") body[f.key] = el.checked;
      else if (f.type === "int") body[f.key] = Number(el.value);
      else if (f.type === "days") body[f.key] = [...form.querySelectorAll('input[name="day"]:checked')].map((c) => c.value).join(",");
      else body[f.key] = el.value.trim();
    }
    if (!body.work_days) return toast("Select at least one work day", true);
    try { await api("/api/settings", { method: "PUT", body }); toast("Settings saved"); renderSettings(); }
    catch (err) { toast(err.message, true); }
  });
  $("#use-my-tz")?.addEventListener("click", (ev) => {
    ev.preventDefault();
    $("#settings").elements.timezone.value = Intl.DateTimeFormat().resolvedOptions().timeZone;
    toast("Time zone filled in — click Save settings");
  });
  $("#test-email")?.addEventListener("click", async () => {
    try { await api("/api/alerts/test-email", { method: "POST" }); toast("Test email sent"); }
    catch (err) { toast(err.message, true); }
  });
  $("#pw").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("/api/auth/change-password", { method: "POST", body: Object.fromEntries(new FormData(ev.target)) }); toast("Password changed"); ev.target.reset(); }
    catch (err) { toast(err.message, true); }
  });
}

// ------------------------------------------------------------------ boot
function setDate(d) { state.date = d > todayStr() ? todayStr() : d; route(); }

$("#login-form").addEventListener("submit", login);
$("#logout").addEventListener("click", logout);
$("#date-picker").addEventListener("change", (e) => e.target.value && setDate(e.target.value));
$("#prev-day").addEventListener("click", () => setDate(shiftDate(state.date, -1)));
$("#next-day").addEventListener("click", () => setDate(shiftDate(state.date, 1)));
$("#today").addEventListener("click", () => setDate(todayStr()));
$("#modal").addEventListener("click", () => $("#modal").classList.add("hidden"));
window.addEventListener("hashchange", route);

(async function boot() {
  if (!state.token) return logout();
  try {
    state.user = await api("/api/auth/me");
    showApp();
  } catch {
    logout();
  }
})();
