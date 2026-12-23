"""Whether the work of the nightly jobs is there. Public, so it names jobs and nothing else."""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BusScheduleCache, DailyForecast, JobExecution, MetroScheduleCache
from ..scheduler import MIN_DAILY_FORECASTS, bus_timetables_fell_short
from ..services.bus_schedule_cache import bus_schedule_cache_service as buses
from ..services.metro_schedule_cache import metro_schedule_cache_service as metro

router = APIRouter(tags=["health"])


def last_night(now: Optional[datetime] = None) -> date:
    """The day of the last finished night. The jobs start from 00:10 to 04:30; until 06:00 the night before counts."""
    return ((now or datetime.now(buses.tz)) - timedelta(hours=6)).date()


@router.get("/health/jobs")
def job_health(db: Session = Depends(get_db)):
    """503 names the jobs whose work for the last night is missing. What is stored counts, not which run stored it."""
    night = last_night()
    yesterday, tomorrow = night - timedelta(days=1), night + timedelta(days=1)

    lines = set(buses.current_line_codes(db))
    timetables = db.query(BusScheduleCache.line_code).filter(
        BusScheduleCache.valid_for.in_((night, tomorrow)), BusScheduleCache.source_status == "SUCCESS"
    )
    stations = {(pair["station_id"], pair["direction_id"]) for pair in metro.get_station_direction_pairs()}
    departures = db.query(MetroScheduleCache.station_id, MetroScheduleCache.direction_id).filter(
        MetroScheduleCache.valid_for == night, MetroScheduleCache.source_status == "SUCCESS"
    )
    forecasts = dict(
        db.query(DailyForecast.date, func.count()).filter(DailyForecast.date.between(yesterday, tomorrow)).group_by(DailyForecast.date).all()
    )
    # Its work is that something is gone, so its log says it: up to which day (target_date) it deleted.
    cleaned = db.query(JobExecution.id).filter(
        JobExecution.job_type == "cleanup_old_forecasts",
        JobExecution.status == "SUCCESS",
        JobExecution.target_date >= night - timedelta(days=3),
    )
    missing = {
        "bus_schedule_prefetch": bus_timetables_fell_short(sum(code in lines for (code,) in timetables), 2 * len(lines)),
        # Turned off on purpose is not a failure.
        "metro_schedule_prefetch": not metro.freeze_cache and (not stations or not stations <= {tuple(row) for row in departures}),
        "daily_forecast": not {night, tomorrow} <= forecasts.keys(),
        "cleanup_old_forecasts": cleaned.first() is None,
        "data_quality_check": any(forecasts.get(day, 0) < MIN_DAILY_FORECASTS for day in (yesterday, night, tomorrow)),
    }
    failing = sorted(job for job, is_missing in missing.items() if is_missing)
    return JSONResponse({"failing": failing}, 503 if failing else 200, headers={"Cache-Control": "no-store"})
