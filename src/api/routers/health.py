"""Whether the nightly jobs did their work. Public, so it names jobs and nothing else."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import JobExecution

router = APIRouter(tags=["health"])

NIGHTLY = {"bus_schedule_prefetch", "metro_schedule_prefetch", "daily_forecast", "cleanup_old_forecasts", "data_quality_check"}
MAX_AGE = timedelta(hours=30)  # they start once a day; the rest is for a late start and the retries


@router.get("/health/jobs")
def job_health(db: Session = Depends(get_db)):
    """503 names the jobs without a good run since yesterday: failed, stuck, or never started."""
    # The clock the jobs write their start with, without a zone like theirs. SKIPPED is a job turned off on purpose.
    good = db.query(JobExecution.job_type).filter(
        JobExecution.status.in_(("SUCCESS", "SKIPPED")), JobExecution.start_time >= datetime.now() - MAX_AGE
    )
    failing = sorted(NIGHTLY - {job for (job,) in good.distinct()})
    return JSONResponse({"failing": failing}, 503 if failing else 200, headers={"Cache-Control": "no-store"})
