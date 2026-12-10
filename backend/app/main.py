import asyncio
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, inspect, select, text

from .alerts import run_checks
from .config import DASHBOARD_DIR, DATA_DIR, SCREENSHOT_DIR
from .database import Base, SessionLocal, engine
from .models import ActivityLog, Alert, CategoryRule, Screenshot, User, utcnow
from .routers import admin, agent, alerts, auth, employees, reports
from .security import hash_password
from .services import get_settings

log = logging.getLogger("monitor")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DEFAULT_RULES = [
    # productive
    ("code.exe", "app", "productive"), ("devenv.exe", "app", "productive"),
    ("pycharm", "app", "productive"), ("idea64.exe", "app", "productive"),
    ("excel.exe", "app", "productive"), ("winword.exe", "app", "productive"),
    ("powerpnt.exe", "app", "productive"), ("outlook", "any", "productive"),
    ("teams", "any", "productive"), ("slack", "any", "productive"), ("zoom", "any", "productive"),
    ("windowsterminal.exe", "app", "productive"), ("powershell", "app", "productive"),
    ("postman", "any", "productive"), ("figma", "any", "productive"),
    ("github", "title", "productive"), ("stack overflow", "title", "productive"),
    ("jira", "title", "productive"), ("confluence", "title", "productive"),
    ("google docs", "title", "productive"), ("google sheets", "title", "productive"),
    # unproductive
    ("youtube", "title", "unproductive"), ("netflix", "title", "unproductive"),
    ("facebook", "title", "unproductive"), ("instagram", "title", "unproductive"),
    ("tiktok", "title", "unproductive"), ("reddit", "title", "unproductive"),
    ("prime video", "title", "unproductive"), ("steam.exe", "app", "unproductive"),
]


def upgrade_schema() -> None:
    """Add columns introduced by newer versions to an existing database (new tables are made by create_all)."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    coltype = col.type.compile(engine.dialect)
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}'))
                    log.info("Database upgraded: added %s.%s", table.name, col.name)


def seed() -> None:
    with SessionLocal() as db:
        if not db.scalar(select(User).limit(1)):
            email = os.getenv("MONITOR_ADMIN_EMAIL", "admin@company.local").lower()
            password = os.getenv("MONITOR_ADMIN_PASSWORD") or secrets.token_urlsafe(9)
            db.add(User(name="Administrator", email=email, password_hash=hash_password(password), role="admin"))
            db.commit()
            note = DATA_DIR / "INITIAL_ADMIN_LOGIN.txt"
            note.write_text(f"email: {email}\npassword: {password}\n\nChange this password after first login, then delete this file.\n")
            log.warning("Created admin account %s (password saved to %s)", email, note)
        if not db.scalar(select(CategoryRule).limit(1)):
            db.add_all(CategoryRule(pattern=p, match_field=f, category=c) for p, f, c in DEFAULT_RULES)
            db.commit()


def purge_old_data() -> None:
    with SessionLocal() as db:
        days = get_settings(db)["retention_days"]
        cutoff = utcnow() - timedelta(days=days)
        old_shots = db.scalars(select(Screenshot).where(Screenshot.taken_at < cutoff)).all()
        for s in old_shots:
            (SCREENSHOT_DIR / s.file_path).unlink(missing_ok=True)
        db.execute(delete(Screenshot).where(Screenshot.taken_at < cutoff))
        db.execute(delete(Alert).where(Alert.created_at < cutoff))
        result = db.execute(delete(ActivityLog).where(ActivityLog.start < cutoff))
        db.commit()
        if result.rowcount or old_shots:
            log.info("Retention: removed %s activity rows and %s screenshots older than %s days",
                     result.rowcount, len(old_shots), days)


async def retention_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(purge_old_data)
        except Exception:
            log.exception("Retention purge failed")
        await asyncio.sleep(6 * 3600)


async def alerts_loop() -> None:
    await asyncio.sleep(10)
    while True:
        try:
            n = await asyncio.to_thread(run_checks)
            if n:
                log.info("Raised %d new alert(s)", n)
        except Exception:
            log.exception("Alert check failed")
        await asyncio.sleep(60)


_initialized = False


def init_app() -> None:
    """Create/upgrade the database and seed defaults. Safe to call more than once.
    Called by the lifespan (uvicorn) and by passenger_wsgi.py (cPanel), where lifespan does not run."""
    global _initialized
    if _initialized:
        return
    Base.metadata.create_all(engine)
    upgrade_schema()
    seed()
    _initialized = True


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_app()
    # Background jobs only when running as a long-lived server (uvicorn). On cPanel, cron.py does this.
    tasks = [asyncio.create_task(retention_loop()), asyncio.create_task(alerts_loop())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="Employee Activity Monitor", version="1.0.0", lifespan=lifespan)

for r in (auth.router, agent.router, employees.router, admin.router, alerts.router, reports.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.middleware("http")
async def no_stale_dashboard(request, call_next):
    """Make browsers/proxies re-check dashboard files so a redeploy shows up immediately."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# Dashboard (static files) is served last so /api routes take precedence.
app.mount("/", StaticFiles(directory=DASHBOARD_DIR, html=True), name="dashboard")
