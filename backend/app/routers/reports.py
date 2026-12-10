import csv
import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User
from ..security import require_manager
from ..services import fetch_logs, load_categorizer, monitored_users, resolve_day, summarize

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _hours(seconds: int) -> str:
    return f"{seconds / 3600:.2f}"


@router.get("/daily.csv")
def daily_csv(
    date_from: str = Query(...),
    date_to: str = Query(...),
    tz_offset: int = Query(0, ge=-840, le=840),
    viewer: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    try:
        d_from, d_to = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except ValueError:
        raise HTTPException(400, "Dates must be YYYY-MM-DD")
    if d_to < d_from or (d_to - d_from).days > 92:
        raise HTTPException(400, "Range must be 0-92 days and date_to >= date_from")

    cz = load_categorizer(db)
    users = monitored_users(db, viewer)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Employee", "Email", "Team", "Active hours", "Idle hours",
                "Productive hours", "Unproductive hours", "Neutral hours", "Productivity %",
                "First activity (UTC)", "Last activity (UTC)", "Top app"])
    day = d_from
    while day <= d_to:
        rng = resolve_day(day.isoformat(), tz_offset)
        for u in users:
            s = summarize(fetch_logs(db, u.id, rng), rng, cz)
            w.writerow([
                day.isoformat(), u.name, u.email, u.team or "",
                _hours(s["active_seconds"]), _hours(s["idle_seconds"]),
                _hours(s["productive_seconds"]), _hours(s["unproductive_seconds"]), _hours(s["neutral_seconds"]),
                s["productivity_pct"], s["first_activity"] or "", s["last_activity"] or "",
                s["top_apps"][0]["app"] if s["top_apps"] else "",
            ])
        day += timedelta(days=1)

    filename = f"activity_{d_from}_{d_to}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
