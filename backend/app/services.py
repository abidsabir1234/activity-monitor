"""Business logic shared by the routers: settings, categorization, summaries, live status."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import ONLINE_THRESHOLD_SEC, SETTINGS_SCHEMA
from .models import ActivityLog, CategoryRule, Device, Setting, User, utcnow

CATEGORIES = ("productive", "unproductive", "neutral")


# ---------------------------------------------------------------- helpers

def iso(dt: datetime | None) -> str | None:
    """Serialize a stored naive-UTC datetime as an ISO string with timezone."""
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None


def parse_utc(value: str) -> datetime:
    """Parse an ISO timestamp into naive UTC."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class DayRange:
    def __init__(self, day: date, start: datetime, end: datetime, tz_offset: int):
        self.day, self.start, self.end, self.tz_offset = day, start, end, tz_offset


def resolve_day(day_str: str | None, tz_offset: int) -> DayRange:
    """tz_offset follows JS getTimezoneOffset(): minutes to add to local time to get UTC."""
    if day_str:
        d = date.fromisoformat(day_str)
    else:
        d = (utcnow() - timedelta(minutes=tz_offset)).date()
    start = datetime.combine(d, time.min) + timedelta(minutes=tz_offset)
    return DayRange(d, start, start + timedelta(days=1), tz_offset)


def day_params(
    day: str | None = Query(None, alias="date", description="YYYY-MM-DD in the viewer's local time"),
    tz_offset: int = Query(0, ge=-840, le=840, description="JS Date.getTimezoneOffset() of the viewer"),
) -> DayRange:
    try:
        return resolve_day(day, tz_offset)
    except ValueError:
        raise HTTPException(400, "Invalid date, expected YYYY-MM-DD")


# ---------------------------------------------------------------- settings

def _parse_setting(kind: type, raw: str, default):
    try:
        if kind is bool:
            return raw == "true"
        return kind(raw)
    except (TypeError, ValueError):
        return default


def get_settings(db: Session) -> dict:
    stored = {row.key: row.value for row in db.scalars(select(Setting))}
    return {
        key: _parse_setting(kind, stored[key], default) if key in stored else default
        for key, (kind, default) in SETTINGS_SCHEMA.items()
    }


def set_settings(db: Session, updates: dict) -> None:
    for key, value in updates.items():
        if key not in SETTINGS_SCHEMA or value is None:
            continue
        stored = ("true" if value else "false") if isinstance(value, bool) else str(value)
        row = db.get(Setting, key)
        if row:
            row.value = stored
        else:
            db.add(Setting(key=key, value=stored))
    db.commit()


# ---------------------------------------------------------------- categorization

# macOS reports app names, not .exe names. Lets rules written for Windows also match the Mac version.
MAC_APP_ALIASES = {
    "code": "code.exe", "visual studio code": "code.exe", "intellij idea": "idea64.exe",
    "microsoft excel": "excel.exe", "microsoft word": "winword.exe", "microsoft powerpoint": "powerpnt.exe",
    "terminal": "windowsterminal.exe", "iterm2": "windowsterminal.exe", "steam": "steam.exe",
    "google chrome": "chrome.exe", "firefox": "firefox.exe", "microsoft edge": "msedge.exe",
}


class Categorizer:
    """Window-title rules win over app rules (so 'YouTube' in Chrome beats 'chrome.exe')."""

    def __init__(self, rules: list[CategoryRule]):
        by_len = sorted(rules, key=lambda r: len(r.pattern), reverse=True)
        self.title_rules = [(r.pattern.lower(), r.category) for r in by_len if r.match_field in ("any", "title")]
        self.app_rules = [(r.pattern.lower(), r.category) for r in by_len if r.match_field in ("any", "app")]
        self._cache: dict[tuple[str, str], str] = {}

    def __call__(self, app: str, title: str) -> str:
        key = (app or "", title or "")
        if key in self._cache:
            return self._cache[key]
        a, t = key[0].lower(), key[1].lower()
        alias = MAC_APP_ALIASES.get(a, "")
        result = "neutral"
        for pattern, cat in self.title_rules:
            if pattern in t:
                result = cat
                break
        else:
            for pattern, cat in self.app_rules:
                if pattern in a or pattern in alias:
                    result = cat
                    break
        self._cache[key] = result
        return result


def load_categorizer(db: Session) -> Categorizer:
    return Categorizer(list(db.scalars(select(CategoryRule))))


# ---------------------------------------------------------------- summaries

def fetch_logs(db: Session, user_id: int, rng: DayRange) -> list[ActivityLog]:
    return list(db.scalars(
        select(ActivityLog)
        .where(ActivityLog.user_id == user_id, ActivityLog.start >= rng.start, ActivityLog.start < rng.end)
        .order_by(ActivityLog.start)
    ))


def summarize(logs: list[ActivityLog], rng: DayRange, cz: Categorizer) -> dict:
    active = idle = 0
    by_cat = {c: 0 for c in CATEGORIES}
    apps: dict[str, int] = defaultdict(int)
    titles: dict[tuple[str, str], int] = defaultdict(int)
    hourly = [{"hour": h, "productive": 0, "unproductive": 0, "neutral": 0, "idle": 0} for h in range(24)]

    for log in logs:
        d = log.duration_sec
        hour = (log.start - timedelta(minutes=rng.tz_offset)).hour
        if log.is_idle:
            idle += d
            hourly[hour]["idle"] += d
            continue
        cat = cz(log.app_name, log.window_title)
        active += d
        by_cat[cat] += d
        hourly[hour][cat] += d
        apps[log.app_name] += d
        if log.window_title:
            titles[(log.app_name, log.window_title)] += d

    top_apps = [
        {"app": a, "seconds": s, "category": cz(a, "")}
        for a, s in sorted(apps.items(), key=lambda kv: kv[1], reverse=True)[:10]
    ]
    top_titles = [
        {"app": a, "title": t, "seconds": s, "category": cz(a, t)}
        for (a, t), s in sorted(titles.items(), key=lambda kv: kv[1], reverse=True)[:15]
    ]
    return {
        "date": rng.day.isoformat(),
        "active_seconds": active,
        "idle_seconds": idle,
        "productive_seconds": by_cat["productive"],
        "unproductive_seconds": by_cat["unproductive"],
        "neutral_seconds": by_cat["neutral"],
        "productivity_pct": round(by_cat["productive"] * 100 / active, 1) if active else 0.0,
        "first_activity": iso(logs[0].start) if logs else None,
        "last_activity": iso(logs[-1].end) if logs else None,
        "top_apps": top_apps,
        "top_titles": top_titles,
        "hourly": hourly,
    }


def build_timeline(logs: list[ActivityLog], cz: Categorizer, gap_sec: int = 20, limit: int = 500) -> list[dict]:
    """Merge consecutive segments of the same window into readable blocks (newest first)."""
    merged: list[dict] = []
    for log in logs:
        last = merged[-1] if merged else None
        if (last and last["app"] == log.app_name and last["title"] == log.window_title
                and last["idle"] == log.is_idle and (log.start - last["_end"]).total_seconds() <= gap_sec):
            last["_end"] = log.end
            last["seconds"] += log.duration_sec
            continue
        merged.append({
            "_start": log.start, "_end": log.end, "app": log.app_name, "title": log.window_title,
            "idle": log.is_idle, "seconds": log.duration_sec,
            "category": "idle" if log.is_idle else cz(log.app_name, log.window_title),
        })
    out = []
    for m in reversed(merged[-limit:]):
        m["start"], m["end"] = iso(m.pop("_start")), iso(m.pop("_end"))
        out.append(m)
    return out


# ---------------------------------------------------------------- live status

def live_status(user: User, now: datetime | None = None) -> dict:
    now = now or utcnow()
    seen = [d for d in user.devices if d.last_seen]
    if not seen:
        return {"status": "offline", "last_seen": None, "current_app": None, "current_title": None, "hostname": None}
    dev: Device = max(seen, key=lambda d: d.last_seen)
    if (now - dev.last_seen).total_seconds() > ONLINE_THRESHOLD_SEC:
        status = "offline"
    else:
        status = "idle" if dev.current_idle else "online"
    return {
        "status": status,
        "last_seen": iso(dev.last_seen),
        "current_app": dev.current_app if status != "offline" else None,
        "current_title": dev.current_title if status != "offline" else None,
        "hostname": dev.hostname,
    }


def user_public(user: User) -> dict:
    return {
        "id": user.id, "name": user.name, "email": user.email, "role": user.role,
        "team": user.team, "is_active": user.is_active, "created_at": iso(user.created_at),
        "devices": [{"id": d.id, "hostname": d.hostname, "last_seen": iso(d.last_seen),
                     "agent_version": d.agent_version} for d in user.devices],
    }


def in_scope(viewer: User, user: User) -> bool:
    """Admins see everyone; a manager with a team sees that team (without a team: everyone);
    employees see only themselves."""
    if viewer.id == user.id or viewer.role == "admin":
        return True
    if viewer.role == "manager":
        return not viewer.team or (user.team or "").strip().lower() == viewer.team.strip().lower()
    return False


def monitored_users(db: Session, viewer: User | None = None) -> list[User]:
    """Active employees (plus anyone who installed the agent), limited to the viewer's scope."""
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.name)).all()
    return [u for u in users if (u.role == "employee" or u.devices) and (viewer is None or in_scope(viewer, u))]
