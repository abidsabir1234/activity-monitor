from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import SCREENSHOT_DIR
from ..database import get_db
from ..models import Device, Screenshot, User, utcnow
from ..security import ensure_can_view, get_current_user, hash_password, require_manager
from ..services import (
    DayRange, build_timeline, day_params, fetch_logs, in_scope, iso, live_status, load_categorizer,
    monitored_users, summarize, user_public,
)

router = APIRouter(prefix="/api", tags=["employees"])

ROLES = ("admin", "manager", "employee")


class EmployeeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8)
    role: str = "employee"
    team: str | None = None


class EmployeeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    team: str | None = None
    role: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8)


def _check_role_change(actor: User, target_role: str) -> None:
    if target_role not in ROLES:
        raise HTTPException(400, f"Role must be one of {ROLES}")
    if target_role != "employee" and actor.role != "admin":
        raise HTTPException(403, "Only an admin can create or promote managers/admins")


def _manageable(db: Session, actor: User, user_id: int) -> User:
    """A user the actor may edit: in scope, and managers may only edit employees."""
    user = ensure_can_view(db, actor, user_id)
    if actor.role != "admin" and user.role != "employee":
        raise HTTPException(403, "Only an admin can edit managers/admins")
    return user


# ------------------------------------------------------------------ dashboard data

@router.get("/overview")
def overview(rng: DayRange = Depends(day_params), viewer: User = Depends(require_manager), db: Session = Depends(get_db)):
    cz = load_categorizer(db)
    now = utcnow()
    rows, team_apps = [], {}
    counts = {"online": 0, "idle": 0, "offline": 0}
    total_active = total_productive = 0

    for user in monitored_users(db, viewer):
        s = summarize(fetch_logs(db, user.id, rng), rng, cz)
        live = live_status(user, now)
        counts[live["status"]] += 1
        total_active += s["active_seconds"]
        total_productive += s["productive_seconds"]
        for a in s["top_apps"]:
            entry = team_apps.setdefault(a["app"], {"app": a["app"], "seconds": 0, "category": a["category"]})
            entry["seconds"] += a["seconds"]
        rows.append({
            "id": user.id, "name": user.name, "email": user.email, "team": user.team, "role": user.role,
            **live,
            "active_seconds": s["active_seconds"], "idle_seconds": s["idle_seconds"],
            "productive_seconds": s["productive_seconds"], "unproductive_seconds": s["unproductive_seconds"],
            "productivity_pct": s["productivity_pct"],
            "first_activity": s["first_activity"], "last_activity": s["last_activity"],
        })

    return {
        "date": rng.day.isoformat(),
        "scope": viewer.team if viewer.role == "manager" and viewer.team else None,
        "employees": rows,
        "totals": {
            "employees": len(rows), **counts,
            "active_seconds": total_active,
            "avg_active_seconds": total_active // len(rows) if rows else 0,
            "productivity_pct": round(total_productive * 100 / total_active, 1) if total_active else 0.0,
        },
        "top_apps": sorted(team_apps.values(), key=lambda a: a["seconds"], reverse=True)[:10],
    }


@router.get("/employees/{user_id}/summary")
def employee_summary(user_id: int, rng: DayRange = Depends(day_params),
                     viewer: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user = ensure_can_view(db, viewer, user_id)
    s = summarize(fetch_logs(db, user.id, rng), rng, load_categorizer(db))
    return {"employee": user_public(user), "live": live_status(user), **s}


@router.get("/employees/{user_id}/timeline")
def employee_timeline(user_id: int, rng: DayRange = Depends(day_params),
                      viewer: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user = ensure_can_view(db, viewer, user_id)
    return build_timeline(fetch_logs(db, user.id, rng), load_categorizer(db))


@router.get("/employees/{user_id}/screenshots")
def employee_screenshots(user_id: int, rng: DayRange = Depends(day_params),
                         viewer: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ensure_can_view(db, viewer, user_id)
    shots = db.scalars(
        select(Screenshot)
        .where(Screenshot.user_id == user_id, Screenshot.taken_at >= rng.start, Screenshot.taken_at < rng.end)
        .order_by(Screenshot.taken_at.desc())
    ).all()
    return [{"id": s.id, "taken_at": iso(s.taken_at)} for s in shots]


@router.get("/screenshots/{shot_id}/image")
def screenshot_image(shot_id: int, viewer: User = Depends(get_current_user), db: Session = Depends(get_db)):
    shot = db.get(Screenshot, shot_id)
    if not shot:
        raise HTTPException(404, "Screenshot not found")
    ensure_can_view(db, viewer, shot.user_id)
    path = (SCREENSHOT_DIR / shot.file_path).resolve()
    if SCREENSHOT_DIR.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "Screenshot file missing")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


# ------------------------------------------------------------------ employee management

@router.get("/employees")
def list_employees(viewer: User = Depends(require_manager), db: Session = Depends(get_db)):
    users = db.scalars(select(User).order_by(User.name)).all()
    return [{**user_public(u), **live_status(u)} for u in users if in_scope(viewer, u)]


@router.get("/teams")
def list_teams(_: User = Depends(require_manager), db: Session = Depends(get_db)):
    teams = db.scalars(select(User.team).where(User.team.is_not(None)).distinct()).all()
    return sorted(t for t in teams if t)


@router.post("/employees", status_code=201)
def create_employee(body: EmployeeCreate, actor: User = Depends(require_manager), db: Session = Depends(get_db)):
    _check_role_change(actor, body.role)
    email = body.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    team = (body.team or "").strip() or None
    if actor.role == "manager" and actor.team:
        team = actor.team  # team managers can only add people to their own team
    user = User(name=body.name.strip(), email=email, password_hash=hash_password(body.password),
                role=body.role, team=team)
    db.add(user)
    db.commit()
    return user_public(user)


@router.patch("/employees/{user_id}")
def update_employee(user_id: int, body: EmployeeUpdate, actor: User = Depends(require_manager),
                    db: Session = Depends(get_db)):
    user = _manageable(db, actor, user_id)
    if body.role is not None and body.role != user.role:
        _check_role_change(actor, body.role)
        if user.id == actor.id:
            raise HTTPException(400, "You cannot change your own role")
        user.role = body.role
    if body.is_active is not None:
        if user.id == actor.id and not body.is_active:
            raise HTTPException(400, "You cannot deactivate yourself")
        user.is_active = body.is_active
    if body.name is not None:
        user.name = body.name.strip()
    if body.team is not None:
        if actor.role == "manager" and actor.team:
            raise HTTPException(403, "Team managers cannot move people to other teams")
        user.team = body.team.strip() or None
    if body.password:
        user.password_hash = hash_password(body.password)
    db.commit()
    return user_public(user)


@router.delete("/employees/{user_id}")
def delete_employee(user_id: int, actor: User = Depends(require_manager), db: Session = Depends(get_db)):
    if actor.role != "admin":
        raise HTTPException(403, "Only an admin can delete accounts")
    user = ensure_can_view(db, actor, user_id)
    if user.id == actor.id:
        raise HTTPException(400, "You cannot delete yourself")
    shots = db.scalars(select(Screenshot).where(Screenshot.user_id == user.id)).all()
    for s in shots:
        (SCREENSHOT_DIR / s.file_path).unlink(missing_ok=True)
    db.delete(user)
    db.commit()
    return {"ok": True}


@router.delete("/devices/{device_id}")
def delete_device(device_id: int, actor: User = Depends(require_manager), db: Session = Depends(get_db)):
    device = db.get(Device, device_id)
    if not device:
        raise HTTPException(404, "Device not found")
    ensure_can_view(db, actor, device.user_id)
    db.delete(device)
    db.commit()
    return {"ok": True}
