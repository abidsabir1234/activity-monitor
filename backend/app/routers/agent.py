"""Endpoints used by the desktop agent installed on employee computers."""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import AGENT_EXE, AGENT_MAC, AGENT_SETTING_KEYS, MAX_SCREENSHOT_BYTES, SCREENSHOT_DIR
from ..database import get_db
from ..models import ActivityLog, Device, Screenshot, User, utcnow
from ..security import get_current_user, get_device, new_device_key
from ..services import get_settings, parse_utc
from .auth import authenticate

router = APIRouter(prefix="/api/agent", tags=["agent"])


class RegisterIn(BaseModel):
    email: str
    password: str
    hostname: str = Field(min_length=1, max_length=255)


class SegmentIn(BaseModel):
    start: str
    end: str
    app: str = Field(default="unknown", max_length=255)
    title: str = Field(default="")
    idle: bool = False


class CurrentIn(BaseModel):
    app: str | None = None
    title: str | None = None
    idle: bool = False


class ActivityIn(BaseModel):
    segments: list[SegmentIn] = Field(default_factory=list, max_length=5000)
    current: CurrentIn | None = None
    agent_version: str | None = Field(default=None, max_length=20)


def _agent_settings(db: Session) -> dict:
    s = get_settings(db)
    return {k: s[k] for k in AGENT_SETTING_KEYS}


@router.post("/register")
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    """The employee signs in once from the agent; the device receives its own API key."""
    user = authenticate(db, request, body.email, body.password)
    device = db.scalar(select(Device).where(Device.user_id == user.id, Device.hostname == body.hostname))
    key = new_device_key()
    if device:
        device.api_key = key  # re-registering rotates the key
    else:
        device = Device(user_id=user.id, hostname=body.hostname, api_key=key)
        db.add(device)
    db.commit()
    return {"device_key": key, "user": {"id": user.id, "name": user.name}, "settings": _agent_settings(db)}


@router.post("/activity")
def upload_activity(body: ActivityIn, device: Device = Depends(get_device), db: Session = Depends(get_db)):
    now = utcnow()
    parsed = []
    for seg in body.segments:
        try:
            start, end = parse_utc(seg.start), parse_utc(seg.end)
        except ValueError:
            continue
        if end <= start or end > now + timedelta(minutes=5):
            continue
        duration = int(round((end - start).total_seconds()))
        if duration < 1 or duration > 3600:
            continue
        parsed.append((start, end, duration, seg))
    parsed.sort(key=lambda p: p[0])

    idle_tail_start = None   # start of the idle period at the end of this batch, if any
    for start, end, duration, seg in parsed:
        db.add(ActivityLog(
            user_id=device.user_id, device_id=device.id, start=start, end=end, duration_sec=duration,
            app_name=(seg.app or "unknown")[:255], window_title=(seg.title or "")[:512], is_idle=seg.idle,
        ))
        idle_tail_start = (idle_tail_start or start) if seg.idle else None

    device.last_seen = now
    if body.agent_version:
        device.agent_version = body.agent_version
    if body.current:
        if body.current.idle:
            if not device.current_idle or device.idle_since is None:
                device.idle_since = idle_tail_start or now
        else:
            device.idle_since = None
        device.current_app = (body.current.app or "")[:255] or None
        device.current_title = (body.current.title or "")[:512] or None
        device.current_idle = body.current.idle
    db.commit()
    return {"accepted": len(parsed), "settings": _agent_settings(db)}


@router.post("/screenshot")
async def upload_screenshot(
    file: UploadFile = File(...),
    taken_at: str | None = Form(None),
    device: Device = Depends(get_device),
    db: Session = Depends(get_db),
):
    if not get_settings(db)["screenshots_enabled"]:
        raise HTTPException(403, "Screenshots are disabled")
    data = await file.read(MAX_SCREENSHOT_BYTES + 1)
    if len(data) > MAX_SCREENSHOT_BYTES:
        raise HTTPException(413, "Screenshot too large")
    if data[:3] == b"\xff\xd8\xff":
        ext = "jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = "png"
    else:
        raise HTTPException(400, "Only JPEG or PNG images are accepted")

    try:
        when = parse_utc(taken_at) if taken_at else utcnow()
    except ValueError:
        when = utcnow()

    rel = f"{device.user_id}/{when:%Y-%m-%d}/{uuid.uuid4().hex}.{ext}"
    path = SCREENSHOT_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)

    db.add(Screenshot(user_id=device.user_id, device_id=device.id, taken_at=when, file_path=rel))
    device.last_seen = utcnow()
    db.commit()
    return {"ok": True}


@router.get("/download/info")
def download_info(_: User = Depends(get_current_user)):
    exists = AGENT_EXE.exists()
    info = {"available": exists, "size": AGENT_EXE.stat().st_size if exists else 0}
    for key, path in AGENT_MAC.items():   # e.g. info["mac-arm"] = {"available": True, "size": ...}
        info[key] = {"available": path.exists(), "size": path.stat().st_size if path.exists() else 0}
    return info


@router.get("/download")
def download_agent(platform: str = "windows", _: User = Depends(get_current_user)):
    if platform in AGENT_MAC:
        path = AGENT_MAC[platform]
        if not path.exists():
            raise HTTPException(404, "The Mac agent has not been built yet (GitHub Actions: Build Mac agent).")
        return FileResponse(path, filename=path.name, media_type="application/zip")
    if not AGENT_EXE.exists():
        raise HTTPException(404, "Agent has not been built yet. Run agent\\build_agent.bat on the server.")
    return FileResponse(AGENT_EXE, filename="ActivityMonitorAgent.exe", media_type="application/octet-stream")
