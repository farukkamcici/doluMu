"""The stored daily journeys of İETT bus lines. Their source stopped answering, so no day is added any more."""
import csv
import io
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import IettDailyJourneys

router = APIRouter(tags=["bus"])


@router.get("/bus/journeys.csv")
def daily_journeys_csv(
    line: Optional[str] = Query(None, max_length=20),
    start: Optional[date] = Query(None, alias="from"),
    end: Optional[date] = Query(None, alias="to"),
    db: Session = Depends(get_db),
):
    """Daily journeys of İETT's 50 busiest lines, 2023-04-27 to 2026-10-17 (date, line, journeys)."""
    q = db.query(IettDailyJourneys)
    if line:
        q = q.filter(IettDailyJourneys.line_code == line)
    if start:
        q = q.filter(IettDailyJourneys.date >= start)
    if end:
        q = q.filter(IettDailyJourneys.date <= end)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date", "line", "journeys"])
    for r in q.order_by(IettDailyJourneys.date, IettDailyJourneys.line_code):
        writer.writerow([r.date.isoformat(), r.line_code, r.journeys])
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="iett_daily_journeys.csv"', "Cache-Control": "public, max-age=3600"},
    )
