import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..alerts import company_now
from ..database import get_db
from ..models import CategoryRule, User
from ..security import require_admin, require_manager
from ..services import CATEGORIES, get_settings, set_settings

router = APIRouter(prefix="/api", tags=["admin"])

_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class SettingsIn(BaseModel):
    screenshots_enabled: bool | None = None
    screenshot_interval_min: int | None = Field(default=None, ge=1, le=240)
    idle_threshold_sec: int | None = Field(default=None, ge=30, le=3600)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    timezone: str | None = Field(default=None, max_length=64)
    work_start: str | None = None
    work_end: str | None = None
    work_days: str | None = None
    alerts_enabled: bool | None = None
    alert_idle_min: int | None = Field(default=None, ge=1, le=600)
    alert_offline_min: int | None = Field(default=None, ge=1, le=600)
    alert_late_min: int | None = Field(default=None, ge=0, le=600)
    alert_unproductive_min: int | None = Field(default=None, ge=1, le=1440)
    email_alerts_enabled: bool | None = None
    alert_emails: str | None = Field(default=None, max_length=255)
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_user: str | None = Field(default=None, max_length=255)
    smtp_password: str | None = Field(default=None, max_length=255)
    smtp_from: str | None = Field(default=None, max_length=255)
    smtp_tls: bool | None = None

    @field_validator("work_start", "work_end")
    @classmethod
    def _time(cls, v):
        if v is not None and not _HM.match(v):
            raise ValueError("use HH:MM, e.g. 09:00")
        return v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        if v is None or not v.strip():
            return "" if v is not None else None
        try:
            ZoneInfo(v.strip())
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown time zone, use a name like Asia/Karachi or Europe/London")
        return v.strip()

    @field_validator("work_days")
    @classmethod
    def _days(cls, v):
        if v is None:
            return v
        days = sorted({d.strip() for d in v.split(",") if d.strip()})
        if not days or any(d not in "1234567" or len(d) != 1 for d in days):
            raise ValueError("comma-separated weekday numbers 1-7 (Monday = 1)")
        return ",".join(days)


class RuleIn(BaseModel):
    pattern: str = Field(min_length=1, max_length=255)
    match_field: str = "any"
    category: str


def _public(settings: dict) -> dict:
    """Never send the SMTP password back to the browser."""
    out = dict(settings)
    out["smtp_password_set"] = bool(out.pop("smtp_password"))
    out["server_time"] = datetime.now().strftime("%H:%M")          # server's own clock
    out["company_time"] = company_now(settings).strftime("%a %H:%M")  # clock used for work hours
    return out


@router.get("/settings")
def read_settings(_: User = Depends(require_manager), db: Session = Depends(get_db)):
    return _public(get_settings(db))


@router.put("/settings")
def update_settings(body: SettingsIn, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    updates = body.model_dump(exclude_none=True)
    if updates.get("smtp_password") == "":
        updates.pop("smtp_password")  # empty field = keep the saved password
    s = {**get_settings(db), **updates}
    if s["work_start"] >= s["work_end"]:
        raise HTTPException(400, "Work end must be after work start")
    set_settings(db, updates)
    return _public(get_settings(db))


@router.get("/categories")
def list_rules(_: User = Depends(require_manager), db: Session = Depends(get_db)):
    rules = db.scalars(select(CategoryRule).order_by(CategoryRule.category, CategoryRule.pattern)).all()
    return [{"id": r.id, "pattern": r.pattern, "match_field": r.match_field, "category": r.category} for r in rules]


@router.post("/categories", status_code=201)
def add_rule(body: RuleIn, _: User = Depends(require_manager), db: Session = Depends(get_db)):
    if body.category not in CATEGORIES:
        raise HTTPException(400, f"Category must be one of {CATEGORIES}")
    if body.match_field not in ("any", "app", "title"):
        raise HTTPException(400, "match_field must be any, app or title")
    rule = CategoryRule(pattern=body.pattern.strip(), match_field=body.match_field, category=body.category)
    db.add(rule)
    db.commit()
    return {"id": rule.id, "pattern": rule.pattern, "match_field": rule.match_field, "category": rule.category}


@router.delete("/categories/{rule_id}")
def delete_rule(rule_id: int, _: User = Depends(require_manager), db: Session = Depends(get_db)):
    rule = db.get(CategoryRule, rule_id)
    if not rule:
        raise HTTPException(404, "Rule not found")
    db.delete(rule)
    db.commit()
    return {"ok": True}
