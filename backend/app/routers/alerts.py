from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..alerts import KIND_LABELS, send_email
from ..database import get_db
from ..models import Alert, User
from ..security import require_admin, require_manager
from ..services import get_settings, in_scope, iso

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def _scope_ids(db: Session, viewer: User) -> list[int]:
    return [u.id for u in db.scalars(select(User)) if in_scope(viewer, u)]


@router.get("")
def list_alerts(unread_only: bool = False, limit: int = Query(200, ge=1, le=1000),
                viewer: User = Depends(require_manager), db: Session = Depends(get_db)):
    q = select(Alert, User.name).join(User, User.id == Alert.user_id).where(Alert.user_id.in_(_scope_ids(db, viewer)))
    if unread_only:
        q = q.where(Alert.is_read.is_(False))
    rows = db.execute(q.order_by(Alert.created_at.desc()).limit(limit)).all()
    return [{
        "id": a.id, "user_id": a.user_id, "user_name": name, "kind": a.kind,
        "kind_label": KIND_LABELS.get(a.kind, a.kind), "message": a.message,
        "created_at": iso(a.created_at), "is_read": a.is_read,
    } for a, name in rows]


@router.get("/count")
def unread_count(viewer: User = Depends(require_manager), db: Session = Depends(get_db)):
    ids = _scope_ids(db, viewer)
    n = len(db.scalars(select(Alert.id).where(Alert.user_id.in_(ids), Alert.is_read.is_(False))).all())
    return {"unread": n}


@router.post("/{alert_id}/read")
def mark_read(alert_id: int, viewer: User = Depends(require_manager), db: Session = Depends(get_db)):
    alert = db.get(Alert, alert_id)
    if not alert or alert.user_id not in _scope_ids(db, viewer):
        raise HTTPException(404, "Alert not found")
    alert.is_read = True
    db.commit()
    return {"ok": True}


@router.post("/read-all")
def mark_all_read(viewer: User = Depends(require_manager), db: Session = Depends(get_db)):
    db.execute(update(Alert).where(Alert.user_id.in_(_scope_ids(db, viewer))).values(is_read=True))
    db.commit()
    return {"ok": True}


@router.post("/test-email")
def test_email(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        send_email(get_settings(db), "Activity Monitor test email",
                   "Email alerts are configured correctly.")
    except Exception as e:
        raise HTTPException(400, f"Email failed: {e}")
    return {"ok": True}
