import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import SECRET_KEY, TOKEN_TTL_HOURS
from .database import get_db
from .models import Device, User

_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, iters, salt_hex, hash_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def create_token(user: User) -> str:
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=TOKEN_TTL_HOURS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def new_device_key() -> str:
    return secrets.token_urlsafe(40)


_bearer = HTTPBearer(auto_error=False)
_unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    token: str | None = Query(None, description="Token for links that cannot send headers (images, downloads)"),
    db: Session = Depends(get_db),
) -> User:
    raw = creds.credentials if creds else token
    if not raw:
        raise _unauthorized
    try:
        payload = jwt.decode(raw, SECRET_KEY, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise _unauthorized
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise _unauthorized
    return user


def require_manager(user: User = Depends(get_current_user)) -> User:
    if user.role not in ("admin", "manager"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Manager access required")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return user


def ensure_can_view(db: Session, viewer: User, target_user_id: int) -> User:
    """Return the target user if the viewer may see them (see services.in_scope)."""
    from .services import in_scope

    user = db.get(User, target_user_id)
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    if not in_scope(viewer, user):
        msg = "You can only view your own activity" if viewer.role == "employee" else "This employee is not in your team"
        raise HTTPException(status.HTTP_403_FORBIDDEN, msg)
    return user


# ------------------------------------------------------------------ brute-force protection

_FAIL_WINDOW_SEC = 300
_FAIL_LIMIT = 5
_failures: dict[str, list[float]] = {}


def check_login_allowed(key: str) -> None:
    now = time.monotonic()
    recent = [t for t in _failures.get(key, []) if now - t < _FAIL_WINDOW_SEC]
    _failures[key] = recent
    if len(recent) >= _FAIL_LIMIT:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again in a few minutes.")


def record_login_failure(key: str) -> None:
    _failures.setdefault(key, []).append(time.monotonic())


def clear_login_failures(key: str) -> None:
    _failures.pop(key, None)


def get_device(x_device_key: str = Header(...), db: Session = Depends(get_db)) -> Device:
    device = db.scalar(select(Device).where(Device.api_key == x_device_key))
    if not device or not device.user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid device key")
    return device
