/* Activity Monitor dashboard — vanilla JS single-page app. */
"use strict";

// Category palette (validated for colour-blind safety on a white surface; always shown with labels)
const COLORS = { productive: "#257de0", unproductive: "#ec4647", neutral: "#a8b0bd", idle: "#f2a600" };
const CAT_LABEL = { productive: "Productive", unproductive: "Unproductive", neutral: "Neutral", idle: "Idle" };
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
const icon = (name) => `<svg class="ic"><use href="#i-${name}"/></svg>`;
const prodBar = (pct) => `<div class="meter"><div class="bar"><span style="width:${Math.min(100, pct)}%"></span></div><b>${pct}%</b></div>`;
const emptyBox = (msg, ic = "chart") => `<div class="empty">${icon(ic)}${msg}</div>`;
function initials(name) {
  const p = String(name || "?").trim().split(/\s+/);
  return ((p[0]?.[0] || "") + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase() || "?";
}
function avatar(name, size = "") {
  let h = 0;
  for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return `<span class="avatar ${size} c${(h % 6) + 1}">${esc(initials(name))}</span>`;
}
const person = (name, sub) => `<div class="person">${avatar(name)}<div class="who"><strong>${esc(name)}</strong>${sub ? `<div class="muted small">${sub}</div>` : ""}</div></div>`;
const fmtLongDate = (str) => new Date(str + "T12:00:00").toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" });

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
  if (!chart.styled) {
    chart.styled = true;
    Object.assign(Chart.defaults.font, { family: getComputedStyle(document.body).fontFamily, size: 12 });
    Chart.defaults.color = "#64748b";
    Object.assign(Chart.defaults.plugins.tooltip, {
      backgroundColor: "#0f172a", padding: 10, cornerRadius: 8, boxPadding: 4, usePointStyle: true,
      titleFont: { weight: "600" }, bodyFont: { size: 12 },
    });
  }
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
  $("#whoami").innerHTML = `<div class="name">${esc(state.user.name)}</div><div class="role">${esc(state.user.role)}</div>`;
  $("#me-avatar").outerHTML = avatar(state.user.name).replace('<span class="avatar', '<span id="me-avatar" class="avatar');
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
  alerts: { title: "Alerts", sub: "Idle, offline, late-start and unproductive-time warnings", manager: true, render: renderAlerts },
  employees: { title: "Employees", sub: "Add people, manage teams, passwords and devices", manager: true, render: renderEmployees },
  categories: { title: "Productivity rules", sub: "Decide which apps and websites count as productive", manager: true, render: renderCategories },
  reports: { title: "Reports", sub: "Export daily activity for payroll or review", manager: true, render: renderReports },
  settings: { title: "Settings", sub: "Monitoring, work hours, alerts and your account", render: renderSettings },
};

function route() {
  if (!state.user) return;
  resetView();
  const [name, param] = location.hash.replace(/^#\//, "").split("/");
  let r = routes[name];
  if (!r || (r.manager && !isManager())) { location.hash = isManager() ? "#/overview" : "#/me"; return; }
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === name));
  $("#page-title").textContent = r.title;
  $("#page-sub").textContent = r.date ? fmtLongDate(state.date) + (state.date === todayStr() ? " · Today, updates live" : "") : r.sub || "";
  $(".topbar-actions").classList.toggle("hidden", !r.date);
  $("#date-picker").value = state.date;
  $("#content").innerHTML = '<div class="loading">Loading…</div>';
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
  const idle = d.employees.reduce((a, e) => a + e.idle_seconds, 0);

  $("#content").innerHTML = `
    ${alerts.length ? `<div class="banner">
      <span class="chip">${icon("bell")}</span>
      <div class="body">
        <div class="head"><span>${alerts.length === 5 ? "5+" : alerts.length} new alert${alerts.length > 1 ? "s" : ""}</span><a href="#/alerts">View all alerts →</a></div>
        <ul>${alerts.map((a) => `<li><span class="kind ${esc(a.kind)}">${esc(a.kind_label)}</span><span>${esc(a.message)}</span><span class="muted small">${fmtAgo(a.created_at)}</span></li>`).join("")}</ul>
      </div>
    </div>` : ""}
    <div class="grid stats">
      ${stat("Online now", t.online, { icon: "power", tone: "green", cap: `of ${t.employees} employee${t.employees === 1 ? "" : "s"}` })}
      ${stat("Idle now", t.idle, { icon: "moon", tone: "amber", cap: "no keyboard or mouse input" })}
      ${stat("Offline", t.offline, { icon: "monitor", tone: "gray", cap: "agent not reporting" })}
      ${stat("Team active time", fmtDur(t.active_seconds), { icon: "clock", tone: "blue", cap: `avg ${fmtDur(t.avg_active_seconds)} per employee` })}
      ${stat("Team productivity", `${t.productivity_pct}%`, { icon: "trend", tone: "violet", cap: `<div class="bar" style="margin-top:8px"><span style="width:${Math.min(100, t.productivity_pct)}%"></span></div>` })}
    </div>
    <div class="card flush mb">
      <div class="card-head"><h3>Employees</h3><span class="sub">${t.employees} total · click a row for details</span></div>
      ${d.employees.length ? `
      <div class="table-wrap"><table>
        <thead><tr><th>Employee</th><th>Status</th><th>Current activity</th><th>First / last</th>
          <th>Active</th><th>Idle</th><th>Productivity</th></tr></thead>
        <tbody>${d.employees.map((e) => `
          <tr class="clickable" data-id="${e.id}">
            <td>${person(e.name, esc(e.team || e.email))}</td>
            <td>${badge(e.status)}<div class="muted small" style="margin-top:4px">${e.status === "offline" ? "seen " + fmtAgo(e.last_seen) : esc(e.hostname || "")}</div></td>
            <td class="title-cell">${e.current_app ? `<strong>${esc(e.current_app)}</strong><div class="muted small">${esc(e.current_title || "")}</div>` : '<span class="muted">—</span>'}</td>
            <td class="num">${e.first_activity ? `${fmtTime(e.first_activity)} – ${fmtTime(e.last_activity)}` : '<span class="muted">—</span>'}</td>
            <td class="num"><strong>${fmtDur(e.active_seconds)}</strong></td>
            <td class="num">${fmtDur(e.idle_seconds)}</td>
            <td>${prodBar(e.productivity_pct)}</td>
          </tr>`).join("")}
        </tbody></table></div>` : `<div style="padding:0 22px 8px">${emptyBox(`No employees yet. Add them on the <a href="#/employees">Employees</a> page, then install the agent on their PCs.`, "users")}</div>`}
    </div>
    <div class="grid half">
      <div class="card"><div class="card-head"><h3>Top applications</h3><span class="sub">whole team, active time</span></div>${rankList(d.top_apps, false)}</div>
      <div class="card"><div class="card-head"><h3>How team time was spent</h3></div>${splitBlock(prod, unprod, neutral, idle)}</div>
    </div>`;

  document.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", () => (location.hash = `#/employee/${tr.dataset.id}`)));
  autoRefresh(renderOverview);
}

/** KPI tile: label, value, optional icon chip and caption. */
const stat = (label, value, o = {}) => `<div class="card stat">
  ${o.icon ? `<span class="chip ${o.tone || ""}">${icon(o.icon)}</span>` : ""}
  <div class="body"><div class="label">${label}</div><div class="value ${o.small ? "sm" : ""}">${value}</div>${o.cap ? `<div class="cap">${o.cap}</div>` : ""}</div>
</div>`;

/** Part-of-whole: one segmented bar + a legend with durations and shares. */
function splitBlock(prod, unprod, neutral, idle) {
  const parts = [["productive", prod], ["unproductive", unprod], ["neutral", Math.max(0, neutral)], ["idle", idle]];
  const total = parts.reduce((a, [, v]) => a + v, 0);
  if (!total) return emptyBox("No activity recorded for this day.");
  const pct = (v) => Math.round((v / total) * 100);
  return `
    <div class="split-total">${fmtDur(total)}<small>tracked in total</small></div>
    <div class="splitbar" role="img" aria-label="Time split">${parts.filter(([, v]) => v > 0).map(([k, v]) =>
      `<span style="width:${(v / total) * 100}%;background:${COLORS[k]}" title="${CAT_LABEL[k]}: ${fmtDur(v)} (${pct(v)}%)"></span>`).join("")}</div>
    <ul class="legend-list">${parts.map(([k, v]) => `<li>${dot(k)}<span class="lbl">${CAT_LABEL[k]}</span><span class="v">${fmtDur(v)}</span><span class="p">${pct(v)}%</span></li>`).join("")}</ul>`;
}

/** Ranked horizontal bars: name, duration, thin bar coloured by category. */
function rankList(rows, withTitle) {
  if (!rows.length) return emptyBox("No data for this day.");
  const max = Math.max(...rows.map((r) => r.seconds), 1);
  return `<ul class="rank">${rows.map((r) => {
    const name = withTitle ? r.title : r.app;
    return `<li title="${esc(name)} — ${CAT_LABEL[r.category] || r.category}">
      <div class="nm">${dot(r.category)}<span>${esc(name) || '<span class="muted">(no title)</span>'}</span></div>
      <div class="val">${fmtDur(r.seconds)}</div>
      ${withTitle ? `<div class="sub">${esc(r.app)}</div>` : ""}
      <div class="track"><span class="${esc(r.category)}" style="width:${Math.max(2, (r.seconds / max) * 100)}%"></span></div>
    </li>`;
  }).join("")}</ul>
  <div class="legend" style="margin-top:16px">${["productive", "unproductive", "neutral"].map((k) => `<span>${dot(k)}${CAT_LABEL[k]}</span>`).join("")}</div>`;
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
    <div class="card mb profile">
      <div class="person">
        ${avatar(e.name, "lg")}
        <div class="who">
          <h3>${esc(e.name)} ${badge(live.status)}</h3>
          <div class="meta">
            <span>${icon("mail")}${esc(e.email)}</span>
            ${e.team ? `<span>${icon("users")}${esc(e.team)}</span>` : ""}
            <span>${icon("monitor")}${e.devices.map((d) => esc(d.hostname)).join(", ") || "agent not installed"}</span>
          </div>
        </div>
      </div>
      <div class="now title-cell">
        ${live.current_app ? `<div class="k">Now using</div><strong>${esc(live.current_app)}</strong><div class="muted small title-cell">${esc(live.current_title || "")}</div>`
                           : `<div class="k">Last seen</div><strong>${fmtAgo(live.last_seen)}</strong>`}
      </div>
    </div>
    <div class="grid stats">
      ${stat("Active time", fmtDur(s.active_seconds), { icon: "clock", tone: "blue", cap: s.first_activity ? `${fmtTime(s.first_activity)} – ${fmtTime(s.last_activity)}` : "no activity yet" })}
      ${stat("Idle time", fmtDur(s.idle_seconds), { icon: "moon", tone: "amber", cap: "away from keyboard" })}
      ${stat("Productive", fmtDur(s.productive_seconds), { icon: "check", tone: "blue", cap: "work apps & sites" })}
      ${stat("Unproductive", fmtDur(s.unproductive_seconds), { icon: "x", tone: "red", cap: "distracting apps & sites" })}
      ${stat("Productivity", `${s.productivity_pct}%`, { icon: "target", tone: "violet", cap: `<div class="bar" style="margin-top:8px"><span style="width:${Math.min(100, s.productivity_pct)}%"></span></div>` })}
    </div>
    <div class="grid two-col">
      <div class="card"><div class="card-head"><h3>Activity by hour</h3><span class="sub">minutes per hour</span></div><div class="chart-box"><canvas id="c-hourly"></canvas></div></div>
      <div class="card"><div class="card-head"><h3>Time split</h3></div>${splitBlock(s.productive_seconds, s.unproductive_seconds, s.neutral_seconds, s.idle_seconds)}</div>
    </div>
    <div class="grid half">
      <div class="card"><div class="card-head"><h3>Top applications</h3></div>${rankList(s.top_apps, false)}</div>
      <div class="card"><div class="card-head"><h3>Top windows &amp; websites</h3></div>${rankList(s.top_titles, true)}</div>
    </div>
    <div class="card flush mb">
      <div class="card-head">
        <h3>Timeline</h3>
        <label class="check small"><input type="checkbox" id="hide-idle"> Hide idle periods</label>
      </div>
      ${timeline.length ? `<div class="table-wrap" style="max-height:480px;overflow-y:auto">
        <table id="timeline"><thead><tr><th>Time</th><th>Duration</th><th>Application</th><th>Window / website</th></tr></thead><tbody>
          ${timeline.map((t) => `<tr data-idle="${t.idle}"><td class="num">${fmtTime(t.start)} – ${fmtTime(t.end)}</td><td class="num">${fmtDur(t.seconds)}</td>
            <td><span class="cat">${dot(t.category)}${esc(t.app)}</span></td><td class="title-cell" title="${esc(t.title)}">${esc(t.title) || '<span class="muted">—</span>'}</td></tr>`).join("")}
        </tbody></table></div>` : `<div style="padding:0 22px 8px">${emptyBox("No activity recorded for this day.", "clock")}</div>`}
    </div>
    <div class="card">
      <div class="card-head"><h3>Screenshots</h3><span class="sub">${shots.length} taken · click to enlarge</span></div>
      ${shots.length ? `<div class="shots">${shots.map((sh) => `
        <div class="shot" data-src="/api/screenshots/${sh.id}/image?token=${encodeURIComponent(state.token)}" data-time="${esc(sh.taken_at)}">
          <img loading="lazy" src="/api/screenshots/${sh.id}/image?token=${encodeURIComponent(state.token)}" alt="screenshot">
          <div>${fmtTime(sh.taken_at)}</div></div>`).join("")}</div>`
        : emptyBox("No screenshots for this day.", "image")}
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
        label: CAT_LABEL[k], data: s.hourly.map((h) => +(h[k] / 60).toFixed(1)), backgroundColor: COLORS[k],
        borderColor: "#ffffff", borderWidth: { top: 2 }, borderRadius: 3, borderSkipped: "bottom", maxBarThickness: 22,
      })),
    },
    options: {
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { position: "top", align: "end", labels: { usePointStyle: true, pointStyle: "rectRounded", boxWidth: 8, boxHeight: 8, padding: 14 } },
        tooltip: { callbacks: { label: (c) => ` ${c.dataset.label}: ${c.parsed.y} min` }, filter: (c) => c.parsed.y > 0 },
      },
      scales: {
        x: { stacked: true, grid: { display: false }, border: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 10 } },
        y: { stacked: true, max: 60, grid: { color: "#eef1f6" }, border: { display: false }, ticks: { stepSize: 15 } },
      },
    },
  });
  autoRefresh(() => renderEmployee(id));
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
      <div class="toolbar">
        <div class="seg-ctl">
          <select id="alert-filter"><option value="unread" ${filter === "unread" ? "selected" : ""}>Unread alerts</option>
            <option value="all" ${filter === "all" ? "selected" : ""}>All alerts (last 300)</option></select>
        </div>
        <button class="btn small" id="read-all">${icon("check")}Mark all as read</button>
      </div>
      ${alerts.length ? `<div class="table-wrap"><table>
        <thead><tr><th>When</th><th>Type</th><th>Employee</th><th>Details</th><th></th></tr></thead>
        <tbody>${alerts.map((a) => `
          <tr class="alert-row ${a.is_read ? "" : "unread"}">
            <td class="num">${esc(new Date(a.created_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" }))}</td>
            <td><span class="kind ${esc(a.kind)}">${esc(a.kind_label)}</span></td>
            <td><a href="#/employee/${a.user_id}">${person(a.user_name)}</a></td>
            <td>${esc(a.message)}</td>
            <td style="text-align:right">${a.is_read ? "" : `<button class="btn small" data-read="${a.id}">Mark read</button>`}</td>
          </tr>`).join("")}</tbody></table></div>`
        : emptyBox(filter === "unread" ? "You're all caught up — no unread alerts." : "No alerts yet.", "bell")}
      <div class="note" style="margin-top:16px">${icon("gear")}<p>Alert rules and thresholds are set under <a href="#/settings">Settings</a>. Alerts are checked every minute.</p></div>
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
    <div class="card mb">
      <div class="card-head"><h3>Add employee</h3></div>
      <form id="add-emp" class="form-row">
        <label>Full name <input name="name" required placeholder="Jane Smith"></label>
        <label>Email <input name="email" type="email" required placeholder="jane@company.com"></label>
        <label>Temporary password <input name="password" type="text" minlength="8" required placeholder="min 8 characters"></label>
        <label>Team <input name="team" list="team-list" placeholder="optional" ${fixedTeam ? `value="${esc(fixedTeam)}" disabled` : ""}></label>
        <datalist id="team-list">${teams.map((t) => `<option value="${esc(t)}">`).join("")}</datalist>
        <label>Role <select name="role">${roleOpts.map((r) => `<option>${r}</option>`).join("")}</select></label>
        <button class="btn primary">${icon("plus")}Add employee</button>
      </form>
      <div class="note" style="margin-top:16px">${icon("shield")}<p>The employee uses this email and password once on their PC to register the monitoring agent, and can also sign in here to see their own activity.
      A <strong>manager with a team</strong> sees only that team; a manager without a team sees everyone.</p></div>
    </div>
    <div class="card flush">
      <div class="card-head"><h3>All people</h3><span class="sub">${users.length} account${users.length === 1 ? "" : "s"}</span></div>
      <div class="table-wrap"><table>
      <thead><tr><th>Name</th><th>Role</th><th>Team</th><th>Status</th><th>Devices</th><th></th></tr></thead>
      <tbody>${users.map((u) => `
        <tr>
          <td><a href="#/employee/${u.id}">${person(u.name, esc(u.email))}</a>${u.is_active ? "" : ' <span class="badge offline">disabled</span>'}</td>
          <td style="text-transform:capitalize">${esc(u.role)}</td><td>${esc(u.team || "—")}</td>
          <td>${badge(u.status)}</td>
          <td>${u.devices.map((d) => `<div style="white-space:nowrap">${esc(d.hostname)} <span class="muted small">${d.agent_version ? "v" + esc(d.agent_version) : ""} · ${fmtAgo(d.last_seen)}</span>
              <a href="#" class="small" data-act="rmdev" data-id="${d.id}" title="Remove device">✕</a></div>`).join("") || '<span class="muted">not installed</span>'}</td>
          <td><div class="actions">
            ${u.id === state.user.id || (!isAdmin() && u.role !== "employee") ? "" : `
              ${fixedTeam ? "" : `<button class="btn small" data-act="team" data-id="${u.id}" data-team="${esc(u.team || "")}">Team</button>`}
              <button class="btn small" data-act="pw" data-id="${u.id}">Reset password</button>
              <button class="btn small" data-act="toggle" data-id="${u.id}" data-active="${u.is_active}">${u.is_active ? "Disable" : "Enable"}</button>
              ${isAdmin() ? `<button class="btn small danger" data-act="del" data-id="${u.id}" data-name="${esc(u.name)}">Delete</button>` : ""}`}
          </div></td>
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
  const MATCH = { any: "App or window title", app: "App name only", title: "Window title only" };
  $("#content").innerHTML = `
    <div class="card mb">
      <div class="card-head"><h3>Add rule</h3></div>
      <form id="add-rule" class="form-row">
        <label>Text to match <input name="pattern" placeholder="e.g. youtube or excel.exe" required></label>
        <label>Match in <select name="match_field"><option value="any">App or window title</option><option value="app">App name only</option><option value="title">Window title only</option></select></label>
        <label>Category <select name="category"><option>productive</option><option>unproductive</option><option>neutral</option></select></label>
        <button class="btn primary">${icon("plus")}Add rule</button>
      </form>
      <div class="note" style="margin-top:16px">${icon("sliders")}<p>Rules apply to past and future data. Window-title rules win over app rules, so "youtube" (title) beats a browser being neutral. Anything unmatched is neutral.</p></div>
    </div>
    <div class="card flush">
      <div class="card-head"><h3>Rules</h3><span class="sub">${rules.length} rule${rules.length === 1 ? "" : "s"}</span></div>
      <div class="table-wrap"><table>
      <thead><tr><th>Text</th><th>Match in</th><th>Category</th><th></th></tr></thead>
      <tbody>${rules.map((r) => `<tr><td><strong>${esc(r.pattern)}</strong></td><td class="muted">${esc(MATCH[r.match_field] || r.match_field)}</td>
        <td><span class="cat">${dot(r.category)}${esc(r.category)}</span></td>
        <td style="text-align:right"><button class="btn small danger" data-del="${r.id}">Remove</button></td></tr>`).join("")}</tbody>
    </table></div></div>`;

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
    <div class="card" style="max-width:760px">
      <div class="stat" style="padding:0 0 18px">
        <span class="chip violet">${icon("file")}</span>
        <div class="body"><h3 style="margin:0 0 4px">Daily activity report (CSV / Excel)</h3>
        <p class="muted" style="margin:0">One row per employee per day: active, idle, productive and unproductive hours, productivity %, first and last activity.</p></div>
      </div>
      <form id="report" class="form-row">
        <label>From <input type="date" name="from" value="${from}" required></label>
        <label>To <input type="date" name="to" value="${to}" required></label>
        <button class="btn primary">${icon("download")}Download CSV</button>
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
  { section: "Monitoring", icon: "monitor" },
  { key: "screenshots_enabled", type: "bool", label: "Capture screenshots (skipped while idle)" },
  { key: "screenshot_interval_min", type: "int", label: "Screenshot every (minutes)", min: 1, max: 240 },
  { key: "idle_threshold_sec", type: "int", label: "Idle after no input for (seconds)", min: 30, max: 3600 },
  { key: "retention_days", type: "int", label: "Delete data older than (days)", min: 1, max: 3650 },
  { section: "Working hours", icon: "calendar" },
  { key: "timezone", type: "text", label: "Company time zone (empty = server clock)", placeholder: "e.g. Asia/Karachi", list: "tz-list" },
  { key: "work_start", type: "time", label: "Work starts" },
  { key: "work_end", type: "time", label: "Work ends" },
  { key: "work_days", type: "days", label: "Work days" },
  { section: "Alerts", icon: "bell" },
  { key: "alerts_enabled", type: "bool", label: "Create alerts" },
  { key: "alert_idle_min", type: "int", label: "Idle longer than (minutes)", min: 1, max: 600 },
  { key: "alert_offline_min", type: "int", label: "Agent stopped for (minutes)", min: 1, max: 600 },
  { key: "alert_late_min", type: "int", label: "No activity this long after start (minutes)", min: 0, max: 600 },
  { key: "alert_unproductive_min", type: "int", label: "Unproductive time per day over (minutes)", min: 1, max: 1440 },
  { section: "Email alerts", icon: "mail" },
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
    return `<div style="display:flex;flex-direction:column;gap:6px;font-size:12.5px;font-weight:500;color:var(--text-2)">${f.label}<div class="days">${WEEKDAYS.map((d, i) =>
      `<label><input type="checkbox" name="day" value="${i + 1}" ${on.includes(String(i + 1)) ? "checked" : ""} ${ro}><span>${d}</span></label>`).join("")}</div></div>`;
  }
  if (f.type === "password") {
    return `<label>${f.label} <input type="password" name="${f.key}" autocomplete="new-password"
      placeholder="${s.smtp_password_set ? "saved — leave empty to keep" : ""}" ${ro}></label>`;
  }
  const type = f.type === "int" ? "number" : f.type === "time" ? "time" : "text";
  const extra = (f.type === "int" ? `min="${f.min}" max="${f.max}" required` : "") + (f.list ? ` list="${f.list}"` : "");
  return `<label>${f.label} <input type="${type}" name="${f.key}" value="${esc(v)}" ${extra} placeholder="${esc(f.placeholder || "")}" ${ro}></label>`;
}

const mb = (bytes) => `${(bytes / 1048576).toFixed(1)} MB`;
const agentUrl = (platform) => `/api/agent/download?platform=${platform}&token=${encodeURIComponent(state.token)}`;

function winAgentSteps(dl) {
  if (!dl.available) {
    return `<p class="muted">${isManager() ? "The Windows installer hasn't been built yet. On a Windows PC, run <code>agent\\build_agent.bat</code>, then refresh this page." : "Ask your manager for the agent installer."}</p>`;
  }
  return `<ol class="steps">
    <li><a class="btn primary small" href="${agentUrl("windows")}">${icon("download")}Download ActivityMonitorAgent.exe</a>
      <span class="muted small">(${mb(dl.size)}, no Python needed)</span></li>
    <li>Run it on the employee's PC. A window asks for the server address
      <code>${esc(location.origin)}</code>, the employee's email and password.</li>
    <li>Done — it runs in the background (icon near the clock) and starts automatically at every login.</li>
  </ol>`;
}

function macAgentSteps(dl) {
  const arm = dl["mac-arm"] || {}, intel = dl["mac-intel"] || {};
  if (!arm.available && !intel.available) {
    return `<p class="muted">${isManager() ? "The Mac app hasn't been built yet. It is built automatically on GitHub (Actions → <strong>Build Mac agent</strong>); then run <code>git pull</code> on the server and refresh this page." : "Ask your manager for the Mac app."}</p>`;
  }
  const btn = (k, info, label) => info.available
    ? `<a class="btn ${k === "mac-arm" ? "primary" : ""} small" href="${agentUrl(k)}">${icon("download")}${label}</a> <span class="muted small">(${mb(info.size)})</span>` : "";
  return `<ol class="steps">
    <li><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        ${btn("mac-arm", arm, "Mac with Apple chip (M series)")} ${btn("mac-intel", intel, "Mac with Intel chip")}</div>
      <span class="muted small">Not sure? Apple menu (top-left) → <em>About This Mac</em>: "Chip: Apple M…" = Apple chip, "Processor: Intel" = Intel.</span></li>
    <li>Open the downloaded zip and drag <strong>ActivityMonitorAgent</strong> into the <strong>Applications</strong> folder.</li>
    <li>Open it from Applications. The first time, macOS says it can't check the app: click <em>Done</em>, then go to
      <em>System Settings → Privacy &amp; Security</em>, scroll down and click <strong>Open Anyway</strong>.</li>
    <li>Enter the server address <code>${esc(location.origin)}</code>, the employee's email and password.</li>
    <li>When asked, allow <strong>Screen Recording</strong> (<em>System Settings → Privacy &amp; Security → Screen &amp; System Audio Recording</em>)
      so window titles and screenshots work, then choose <em>Quit &amp; Reopen</em>.</li>
    <li>Done — it runs in the menu bar at the top of the screen and starts automatically at every login.</li>
  </ol>`;
}

async function renderSettings() {
  const [s, dl] = isManager()
    ? await Promise.all([api("/api/settings"), api("/api/agent/download/info")])
    : [null, await api("/api/agent/download/info")];
  const ro = isAdmin() ? "" : "disabled";

  let groups = "", open = false;
  for (const f of SETTING_FIELDS) {
    if (f.section) { groups += `${open ? "</div>" : ""}<div class="section-title">${icon(f.icon)}${f.section}</div><div class="settings-grid">`; open = true; }
    else groups += settingInput(f, s || {}, ro);
  }
  if (open) groups += "</div>";

  $("#content").innerHTML = `
    ${s ? `<div class="card mb">
      <div class="card-head"><h3>System settings</h3>${isAdmin() ? "" : '<span class="sub">Only an admin can change these.</span>'}</div>
      <form id="settings">
        ${groups}
        <datalist id="tz-list">${(Intl.supportedValuesOf ? Intl.supportedValuesOf("timeZone") : []).map((z) => `<option value="${z}">`).join("")}</datalist>
        <div class="note" style="margin-top:18px">${icon("clock")}<p>
          Work hours and alerts use <strong>${esc(s.timezone || "the server clock")}</strong>: it is now <strong>${esc(s.company_time)}</strong> there
          (server clock ${esc(s.server_time)}, your computer ${esc(new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))}).
          ${!s.timezone ? `Your time zone looks like <a href="#" id="use-my-tz">${esc(Intl.DateTimeFormat().resolvedOptions().timeZone)}</a> — click to use it.` : ""}
        </p></div>
        ${isAdmin() ? `<div style="display:flex;gap:10px;margin-top:20px;flex-wrap:wrap">
          <button class="btn primary">Save settings</button>
          <button type="button" class="btn" id="test-email">${icon("mail")}Send test email</button></div>` : ""}
      </form>
      <p class="muted small" style="margin:14px 0 0">Agents pick up monitoring changes within a minute. Alerts are checked every minute.</p>
    </div>` : ""}
    <div class="grid half" style="align-items:start">
      <div class="card">
        <div class="card-head"><h3>Install the agent</h3>
          <div class="tabs" role="tablist">
            <button type="button" class="tab" data-os="win">${icon("monitor")}Windows</button>
            <button type="button" class="tab" data-os="mac">${icon("laptop")}Mac</button>
          </div>
        </div>
        <div data-os-panel="win">${winAgentSteps(dl)}</div>
        <div data-os-panel="mac">${macAgentSteps(dl)}</div>
        ${location.protocol === "https:" ? `<p class="muted small">This server uses HTTPS. If its certificate is self-signed, copy <code>backend\\certs\\cert.pem</code> next to the agent as <code>server_cert.pem</code>, or on a Mac into <code>~/Library/Application Support/ActivityMonitor</code>.</p>` : ""}
      </div>
      <div class="card">
        <div class="card-head"><h3>Change my password</h3></div>
        <form id="pw" class="form-stack">
          <label>Current password <input type="password" name="current_password" required autocomplete="current-password"></label>
          <label>New password (min 8) <input type="password" name="new_password" minlength="8" required autocomplete="new-password"></label>
          <button class="btn primary" style="align-self:flex-start">${icon("lock")}Change password</button>
        </form>
      </div>
    </div>`;

  const showOs = (os) => {
    document.querySelectorAll("[data-os]").forEach((t) => t.classList.toggle("active", t.dataset.os === os));
    document.querySelectorAll("[data-os-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.osPanel !== os));
  };
  document.querySelectorAll("[data-os]").forEach((t) => t.addEventListener("click", () => showOs(t.dataset.os)));
  showOs(/Mac/i.test(navigator.userAgent) ? "mac" : "win");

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
