from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User
from ..security import (
    check_login_allowed, clear_login_failures, create_token, get_current_user, hash_password,
    record_login_failure, verify_password,
)
from ..services import user_public

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


def authenticate(db: Session, request: Request, email: str, password: str) -> User:
    """Shared by dashboard login and agent registration; rate-limited per email + IP."""
    email = email.strip().lower()
    key = f"{email}|{request.client.host if request.client else '?'}"
    check_login_allowed(key)
    user = db.scalar(select(User).where(User.email == email))
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        record_login_failure(key)
        raise HTTPException(401, "Invalid email or password")
    clear_login_failures(key)
    return user


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = authenticate(db, request, body.email, body.password)
    return {"token": create_token(user), "user": user_public(user)}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_public(user)


@router.post("/change-password")
def change_password(body: ChangePasswordIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    db.add(user)
    db.commit()
    return {"ok": True}
