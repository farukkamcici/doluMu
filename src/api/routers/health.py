"""Whether the work of the nightly jobs is there. Public, so it names jobs and nothing else.

The timetables are not made here any more: the app API reads and watches them (repo dolumu-mobile, GET /app/feed/jobs).
`planned_trips` only says whether their trips arrived here.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..istanbul import ISTANBUL
from ..models import DailyForecast, JobExecution, PlannedTrips
from ..scheduler import MIN_DAILY_FORECASTS

router = APIRouter(tags=["health"])

STARTED = datetime.now(ISTANBUL)
FIRST_RUN = timedelta(minutes=10)  # the first refresh of the trips starts with the API


def last_night(now: Optional[datetime] = None) -> date:
    """The day of the last finished night. The jobs start from 04:00 to 04:30; until 06:00 the night before counts."""
    return ((now or datetime.now(ISTANBUL)) - timedelta(hours=6)).date()


def trips_due(now: Optional[datetime] = None) -> set:
    """The days whose trips must be there. The refresh runs every hour, day and night: today's are due always, tomorrow's
    from 02:00 (one run may fail), and none while the first run after a start may still be on its way."""
    now = now or datetime.now(ISTANBUL)
    if now - STARTED < FIRST_RUN:
        return set()
    return {now.date()} | ({now.date() + timedelta(days=1)} if now.hour >= 2 else set())


@router.get("/health/jobs")
def job_health(db: Session = Depends(get_db)):
    """503 names the jobs whose work for the last night is missing. What is stored counts, not which run stored it."""
    night = last_night()
    yesterday, tomorrow = night - timedelta(days=1), night + timedelta(days=1)

    forecasts = dict(
        db.query(DailyForecast.date, func.count()).filter(DailyForecast.date.between(yesterday, tomorrow)).group_by(DailyForecast.date).all()
    )
    # Its work is that something is gone, so its log says it: up to which day (target_date) it deleted.
    cleaned = db.query(JobExecution.id).filter(
        JobExecution.job_type == "cleanup_old_forecasts",
        JobExecution.status == "SUCCESS",
        JobExecution.target_date >= night - timedelta(days=3),
    )
    due = trips_due()
    # A row that knows no hour says nothing: with only such rows every bus shows one trip an hour.
    planned = {row.date for row in db.query(PlannedTrips).filter(PlannedTrips.date.in_(due)) if any(n is not None for n in row.trips)}
    missing = {
        "daily_forecast": not {night, tomorrow} <= forecasts.keys(),
        "cleanup_old_forecasts": cleaned.first() is None,
        "planned_trips": not due <= planned,
        "data_quality_check": any(forecasts.get(day, 0) < MIN_DAILY_FORECASTS for day in (yesterday, night, tomorrow)),
    }
    failing = sorted(job for job, is_missing in missing.items() if is_missing)
    return JSONResponse({"failing": failing}, 503 if failing else 200, headers={"Cache-Control": "no-store"})
