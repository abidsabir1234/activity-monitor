"""Alert rules, checked every minute in the background, with optional email delivery.

Rules (all thresholds editable in Settings; times use the company time zone from Settings,
or the server's clock if none is set):
  long_idle      employee's agent is running but there has been no input for N minutes (work hours)
  agent_offline  an agent that reported today stopped reporting for N minutes during work hours
  late_start     no activity at all N minutes after the work day started
  unproductive   unproductive time today reached N minutes
"""
import logging
import smtplib
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import ONLINE_THRESHOLD_SEC
from .database import SessionLocal
from .models import ActivityLog, Alert, User, utcnow
from .services import fetch_logs, get_settings, load_categorizer, monitored_users, resolve_day

log = logging.getLogger("monitor.alerts")

KIND_LABELS = {
    "long_idle": "Long idle",
    "agent_offline": "Agent stopped",
    "late_start": "Late start",
    "unproductive": "Unproductive time",
}


def server_tz_offset() -> int:
    """Minutes to add to server local time to get UTC (same convention as JS getTimezoneOffset)."""
    return -int(datetime.now().astimezone().utcoffset().total_seconds() // 60)


def company_tz_offset(settings: dict, now_utc: datetime | None = None) -> int:
    """Offset of the company time zone from Settings (e.g. 'Asia/Karachi'); server clock if not set."""
    name = (settings.get("timezone") or "").strip()
    if name:
        try:
            now_utc = (now_utc or utcnow()).replace(tzinfo=timezone.utc)
            return -int(now_utc.astimezone(ZoneInfo(name)).utcoffset().total_seconds() // 60)
        except (ZoneInfoNotFoundError, ValueError):
            log.warning("Unknown time zone %r in settings; using the server clock", name)
    return server_tz_offset()


def company_now(settings: dict) -> datetime:
    """Current time in the company time zone (naive)."""
    return utcnow() - timedelta(minutes=company_tz_offset(settings))


def parse_hm(value: str) -> time:
    h, m = value.strip().split(":")
    return time(int(h), int(m))


def _local(dt_utc: datetime, tz: int) -> str:
    return (dt_utc - timedelta(minutes=tz)).strftime("%H:%M")


class _Collector:
    def __init__(self, db: Session):
        self.db = db
        self.new: list[Alert] = []

    def raise_alert(self, user: User, kind: str, key: str, message: str) -> None:
        if self.db.scalar(select(Alert.id).where(Alert.dedup_key == key)):
            return
        alert = Alert(user_id=user.id, kind=kind, dedup_key=key[:200], message=message[:500])
        self.db.add(alert)
        self.db.flush()
        self.new.append(alert)


def evaluate(db: Session, now: datetime | None = None, tz: int | None = None) -> list[Alert]:
    """Create any due alerts and return the new ones (caller commits)."""
    s = get_settings(db)
    if not s["alerts_enabled"]:
        return []
    now = now or utcnow()
    tz = company_tz_offset(s, now) if tz is None else tz
    local_now = now - timedelta(minutes=tz)
    today = local_now.date()
    rng = resolve_day(today.isoformat(), tz)

    try:
        work_start = datetime.combine(today, parse_hm(s["work_start"]))
        work_end = datetime.combine(today, parse_hm(s["work_end"]))
    except ValueError:
        log.warning("Invalid work hours %r-%r; alerts skipped", s["work_start"], s["work_end"])
        return []
    workday = str(today.isoweekday()) in [d.strip() for d in s["work_days"].split(",")]
    in_work = workday and work_start <= local_now <= work_end
    work_start_utc = work_start + timedelta(minutes=tz)

    out = _Collector(db)
    cz = load_categorizer(db)

    for user in monitored_users(db):
        if not user.devices:
            continue  # agent never installed: nothing to judge

        for dev in user.devices:
            if not dev.last_seen:
                continue
            online = (now - dev.last_seen).total_seconds() <= ONLINE_THRESHOLD_SEC

            if in_work and online and dev.current_idle and dev.idle_since:
                idle_min = (now - dev.idle_since).total_seconds() / 60
                if idle_min >= s["alert_idle_min"]:
                    out.raise_alert(
                        user, "long_idle", f"idle:{dev.id}:{dev.idle_since:%Y%m%d%H%M%S}",
                        f"{user.name} has been idle since {_local(dev.idle_since, tz)} "
                        f"({int(idle_min)} min) on {dev.hostname}.")

            if in_work and not online and dev.last_seen >= work_start_utc:
                off_min = (now - dev.last_seen).total_seconds() / 60
                if off_min >= s["alert_offline_min"]:
                    out.raise_alert(
                        user, "agent_offline", f"offline:{dev.id}:{dev.last_seen:%Y%m%d%H%M%S}",
                        f"The agent on {user.name}'s computer {dev.hostname} stopped reporting at "
                        f"{_local(dev.last_seen, tz)} during work hours (computer off, agent closed or no network).")

        if workday and work_start + timedelta(minutes=s["alert_late_min"]) <= local_now <= work_end:
            first = db.scalar(select(ActivityLog.id).where(
                ActivityLog.user_id == user.id, ActivityLog.start >= rng.start, ActivityLog.start < rng.end).limit(1))
            if first is None:
                out.raise_alert(
                    user, "late_start", f"late:{user.id}:{today}",
                    f"{user.name} has no activity today yet ({s['alert_late_min']} min after the "
                    f"{s['work_start']} start).")

        logs = fetch_logs(db, user.id, rng)
        unprod = sum(l.duration_sec for l in logs if not l.is_idle and cz(l.app_name, l.window_title) == "unproductive")
        if unprod >= s["alert_unproductive_min"] * 60:
            out.raise_alert(
                user, "unproductive", f"unprod:{user.id}:{today}",
                f"{user.name} has spent {unprod // 60} min on unproductive apps/websites today.")

    return out.new


def send_email(settings: dict, subject: str, body: str) -> None:
    recipients = [e.strip() for e in settings["alert_emails"].split(",") if e.strip()]
    if not settings["smtp_host"] or not recipients:
        raise ValueError("Set the SMTP server and at least one alert recipient first")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings["smtp_from"] or settings["smtp_user"] or "activity-monitor@localhost"
    msg["To"] = ", ".join(recipients)
    msg.set_content(body)
    port = settings["smtp_port"]
    if port == 465:
        smtp = smtplib.SMTP_SSL(settings["smtp_host"], port, timeout=20)
    else:
        smtp = smtplib.SMTP(settings["smtp_host"], port, timeout=20)
    with smtp:
        if port != 465 and settings["smtp_tls"]:
            smtp.starttls()
        if settings["smtp_user"]:
            smtp.login(settings["smtp_user"], settings["smtp_password"])
        smtp.send_message(msg)


def run_checks() -> int:
    """One background pass: evaluate rules, commit, email new alerts. Returns count."""
    with SessionLocal() as db:
        new = evaluate(db)
        db.commit()
        if not new:
            return 0
        s = get_settings(db)
        if s["email_alerts_enabled"]:
            names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_({a.user_id for a in new})))}
            lines = [f"- [{KIND_LABELS.get(a.kind, a.kind)}] {a.message}" for a in new]
            subject = (f"Activity alert: {new[0].message[:80]}" if len(new) == 1
                       else f"{len(new)} activity alerts ({', '.join(sorted(set(names.values())))[:80]})")
            try:
                send_email(s, subject, "New alerts from Activity Monitor:\n\n" + "\n".join(lines))
            except Exception as e:
                log.warning("Could not email alerts: %s", e)
        return len(new)
