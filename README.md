# Employee Activity Monitor

Shows managers, in one dashboard, how employees spend time on their work computers: who is online,
idle or offline right now, which apps and websites they use, how productive each day is, optional
periodic screenshots, and alerts for long idle time, stopped agents, late starts and unproductive time.

```
 Employee PCs                    Server (this repo)                 Managers
┌──────────────┐  every 60 s   ┌───────────────────────┐  browser  ┌────────────┐
│ Agent (.exe) │ ────────────▶ │ backend/  FastAPI      │ ◀──────── │ dashboard/ │
│ tray icon,   │  HTTP(S)/JSON │ SQLite, alerts, email, │           │ overview,  │
│ auto-start   │               │ reports, retention     │           │ alerts ... │
└──────────────┘               └───────────────────────┘           └────────────┘
```

## What is recorded and what is not

| Recorded | Not recorded |
|---|---|
| Active application name (e.g. `EXCEL.EXE`) | Keystrokes or typed text |
| Active window title (shows the website/document name) | Passwords, messages, file contents |
| Idle time (only *whether* keyboard/mouse were used) | Anything while the agent is stopped |
| Screenshots every N minutes (optional, skipped while idle) | Webcam or microphone |

Employees see a tray icon with a "What is recorded?" notice, and can sign in to the dashboard to see
their own data (**My activity**). Tell employees about the monitoring and get written consent before
you deploy it; many countries require this (GDPR in the EU, local labour laws).

---

## 1. Start the server

Double-click **`run_server.bat`** (first start installs everything), then open **http://localhost:8000**.

On first start an admin account is created; its login is saved in
`backend\data\INITIAL_ADMIN_LOGIN.txt`. Sign in, change the password under **Settings**, then delete that file.

For other PCs to connect, allow **port 8000** in Windows Firewall and use this PC's address,
e.g. `http://192.168.1.10:8000`.

## 2. Add employees

**Employees → Add employee**: name, email, temporary password, team, role.

| Role | Can do |
|---|---|
| admin | everything, including settings and deleting accounts |
| manager **with** a team | sees and manages only their team |
| manager **without** a team | sees and manages all employees |
| employee | sees only their own activity |

## 3. Install the agent on each employee PC

**Option A — the .exe (no Python needed)**

1. On the server, run **`agent\build_agent.bat`** once. This creates `agent\dist\ActivityMonitorAgent.exe`.
2. On the employee PC, open the dashboard → **Settings → Download ActivityMonitorAgent.exe**
   (or copy the file over).
3. Run it. A window asks for the server address and the employee's email and password.
4. Done. It runs in the background with an icon near the clock and starts automatically at every login.

> **Managed PCs:** Windows *Application Control / Device Guard* blocks unsigned programs.
> On such PCs, IT must allow or code-sign `ActivityMonitorAgent.exe`, or use option B.

**Option B — with Python 3.10+**

```powershell
cd agent
pip install -r requirements.txt
python agent.py
```

**Mac:** download the zip for the Mac's chip (Apple or Intel) from **Settings → Install the agent → Mac** and
follow the steps shown there (move to Applications, *Open Anyway*, allow *Screen Recording*). GitHub builds the
Mac app automatically whenever the agent changes (`.github/workflows/build-mac-agent.yml`). To build it yourself,
run `agent/build_agent_mac.sh` on a Mac. Its data is in `~/Library/Application Support/ActivityMonitor/`, and
`server_cert.pem` also goes there.

**Agent commands** (`ActivityMonitorAgent.exe` or `python agent.py`):

| Command | Does |
|---|---|
| *(no options)* | run; asks to register on first start, then enables auto-start |
| `--register` | register again (e.g. new password or server) |
| `--uninstall` | remove auto-start and the registration from this PC |
| `--no-tray` / `--no-startup` | run without the tray icon / without auto-start |

The agent keeps its settings, offline buffer and log in `%LOCALAPPDATA%\ActivityMonitor\`. If the
server is unreachable it stores the data and sends it later. Only one copy runs per user.

---

## Dashboard pages

- **Overview**: new alerts; online/idle/offline counts; team productivity; every employee's current
  app, start and end times, active and idle time, and productivity. Click a row for details.
  Refreshes every 30 s.
- **Employee page**: activity by hour, productive/unproductive split, top apps, top windows and
  websites, full timeline and screenshots. Use the date picker for past days.
- **Alerts**: unread and past alerts, with "mark read". The red badge in the menu shows the unread count.
- **Productivity rules**: what counts as productive or unproductive (e.g. `youtube` → unproductive).
  Rules also apply to past data.
- **Reports**: CSV (opens in Excel), one row per employee per day.
- **Settings**: screenshots, idle threshold, data retention, working hours, alert thresholds, email
  alerts (SMTP, with a test button), agent download.

### Alerts (checked every minute, during working hours)

| Alert | When |
|---|---|
| Long idle | agent running but no keyboard/mouse input for N minutes (default 30) |
| Agent stopped | an agent that reported today stopped for N minutes (default 15): PC off, agent closed or no network |
| Late start | no activity N minutes after work starts (default 30) |
| Unproductive time | unproductive time today over N minutes (default 60) |

To receive alerts by email, fill in **Settings → Email alerts** (e.g. Office 365: `smtp.office365.com`,
port 587; Gmail: `smtp.gmail.com`, port 587 with an app password), then press **Send test email**.

---

## HTTPS (recommended when PCs connect over the network)

1. Run **`backend\make_cert.bat`**. It creates a certificate for this PC's name and IP addresses
   in `backend\certs\` (uses the OpenSSL that comes with Git for Windows).
2. Restart `run_server.bat`. It switches to **https://** automatically when the certificate exists.
3. Copy `backend\certs\cert.pem` next to the agent on each PC, renamed to **`server_cert.pem`**, and
   register with `https://<server>:8000`. Without that file, the agent refuses the self-signed certificate.

For a server on the internet, use a real certificate instead (e.g. Caddy with Let's Encrypt in front
of port 8000).

## Security built in

- Passwords stored as PBKDF2-SHA256 hashes; dashboard sessions use signed tokens (12 h).
- Each PC gets its own device key; removing a device or disabling an employee blocks it immediately.
- 5 wrong passwords lock that login for 5 minutes.
- The SMTP password is never sent back to the browser.
- Old data (activity, screenshots, alerts) is deleted automatically after the retention period.

## Project layout

```
run_server.bat           start the server (HTTP or HTTPS)
backend/app/
  main.py                startup, database upgrade, seeding, retention and alert background jobs
  models.py              users, devices, activity_logs, screenshots, alerts, category_rules, settings
  services.py            categorisation, daily summaries, live status, team scope
  alerts.py              alert rules and email delivery
  security.py            password hashing, tokens, device keys, permissions, login lockout
  routers/               auth, agent, employees, alerts, admin (settings/rules), reports
backend/make_cert.bat    create an HTTPS certificate
agent/agent.py           Windows + macOS agent (tray icon, auto-start, offline buffer)
agent/build_agent.bat    build ActivityMonitorAgent.exe
dashboard/               index.html, app.js, styles.css (no build step)
```

## Notes

- **Live hosting on cPanel (via GitHub):** see [DEPLOY_CPANEL.md](DEPLOY_CPANEL.md).
- Back up `backend\data\` (database and screenshots).
- Upgrading: replace the code and restart; the database is upgraded automatically.
- This PC's Application Control policy blocks SQLAlchemy's compiled DLL, so `run_server.bat` installs
  the pure-Python version. Speed is the same for this workload.
- PostgreSQL: set `DATABASE_URL=postgresql+psycopg://user:pass@host/db` (and `pip install psycopg[binary]`).
