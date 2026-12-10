# Deploy on cPanel with Git Version Control

Live address: **https://demo1.compilinglogics.com**

Requires a cPanel plan with **Git Version Control**, **Setup Python App** (Python **3.10+**) and **Cron Jobs**.

```
 your PC ── git push ──▶ GitHub ── Update from Remote ──▶ cPanel repo ── Deploy HEAD Commit ──▶ ~/activitymonitor (live app)
```

`.cpanel.yml` (in this repo) does the deploy: it copies the code to `~/activitymonitor`, installs packages
and restarts the app. Your database and screenshots (`~/activitymonitor/backend/data`) are never touched.

---

## One-time setup

### 1. Subdomain and HTTPS
1. cPanel → **Domains**: `demo1.compilinglogics.com` should exist. Note its **document root**
   (e.g. `/home/USER/demo1.compilinglogics.com`). Move any old files out of that folder.
2. cPanel → **SSL/TLS Status** → select `demo1.compilinglogics.com` → **Run AutoSSL**.

### 2. Create the Python app (before the first deploy)
cPanel → **Setup Python App** → **Create Application**:

| Field | Value |
|---|---|
| Python version | 3.11 or 3.12 (at least 3.10) |
| Application root | `activitymonitor` |
| Application URL | `demo1.compilinglogics.com` |
| Application startup file | `passenger_wsgi.py` |
| Application entry point | `application` |

Environment variables (add before the first start):

| Name | Value |
|---|---|
| `MONITOR_ADMIN_EMAIL` | your admin email |
| `MONITOR_ADMIN_PASSWORD` | a strong password |

Click **Create**.

### 3. Connect the GitHub repository
**Public repo:** skip to step 3c.

**Private repo** (recommended): cPanel needs a key to read it.
- a. cPanel → **SSH Access** → **Manage SSH Keys** → **Generate a New Key** (no passphrase) →
  then **Manage** → **Authorize**. Click **View/Download** on the public key and copy it.
- b. GitHub → your repo → **Settings → Deploy keys → Add deploy key** → paste it (read-only is enough).
- c. cPanel → **Git Version Control** → **Create**:
  - Clone URL: `git@github.com:YOUR-NAME/YOUR-REPO.git` (private) or `https://github.com/YOUR-NAME/YOUR-REPO.git` (public)
  - Repository path: `repositories/activity-monitor`
  - Repository name: `activity-monitor`

### 4. First deploy
cPanel → **Git Version Control** → **Manage** (activity-monitor) → **Pull or Deploy** tab →
**Deploy HEAD Commit**. Wait about a minute (it installs the packages).

Open **https://demo1.compilinglogics.com** and sign in with the email and password from step 2.

If the page shows an error, open **Setup Python App** → your app → **Run Pip Install** with
`requirements-cpanel.txt`, then **Restart**.

### 5. Cron jobs (alerts and data cleanup)
cPanel → **Cron Jobs**. Take `USER` and the Python version from the "virtual environment" line shown at
the top of your Setup Python App page:

| Schedule | Command |
|---|---|
| Once per minute | `cd /home/USER/activitymonitor && /home/USER/virtualenv/activitymonitor/3.11/bin/python backend/cron.py alerts >/dev/null 2>&1` |
| Once per day | `cd /home/USER/activitymonitor && /home/USER/virtualenv/activitymonitor/3.11/bin/python backend/cron.py retention >/dev/null 2>&1` |

### 6. Connect a PC
On any PC: open https://demo1.compilinglogics.com, sign in as the employee →
**Settings → Download ActivityMonitorAgent.exe** → run it → server address
**`https://demo1.compilinglogics.com`** (no `:8000`) → email and password → **Register**.

---

## Every update after that
1. On your PC: `git add -A`, `git commit -m "..."`, `git push`
2. cPanel → **Git Version Control** → **Manage** → **Pull or Deploy** →
   **Update from Remote**, then **Deploy HEAD Commit**.

The app restarts by itself; data is kept.

## Troubleshooting
| Problem | Fix |
|---|---|
| "Deploy HEAD Commit" is greyed out | the repo needs `.cpanel.yml` and a clean working tree. Click **Update from Remote** first |
| 500 error / "Incomplete response" | Python 3.10+? **Run Pip Install** → **Restart**. Errors are in `~/activitymonitor/stderr.log` |
| An old website shows instead of the app | remove the old files from the subdomain's document root, then **Restart** the app |
| Clone fails for a private repo | the deploy key is missing or not authorized (step 3a–3b) |
| No alerts | run the cron command once in cPanel **Terminal** to see the error |
| First page load is slow | normal on shared hosting: the app sleeps when unused |
