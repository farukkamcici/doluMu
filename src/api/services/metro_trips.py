"""Trains per hour of a rail line, for the capacity in the forecasts.

They come from the timetables in `metro_schedules`, which nothing has written since October 2026: the server cannot reach
Metro İstanbul any more. The forecasts keep counting with those rows, so do not delete them. The departures people see come
from the app API.
"""

from datetime import date
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from ..models import MetroScheduleCache
from .metro_service import metro_service


def _stored_times(db: Session, station_id: int, direction_id: int, day: date) -> List[str]:
    """That day's timetable, otherwise the newest one before it, whatever its age."""
    rows = db.query(MetroScheduleCache).filter(
        MetroScheduleCache.station_id == station_id,
        MetroScheduleCache.direction_id == direction_id,
    )
    row = (
        rows.filter(MetroScheduleCache.valid_for == day, MetroScheduleCache.source_status == "SUCCESS").one_or_none()
        or rows.filter(MetroScheduleCache.valid_for <= day).order_by(MetroScheduleCache.valid_for.desc()).first()
    )
    data = (row.payload or {}).get("Data") if row else None
    if not isinstance(data, list):
        return []
    times = [((entry or {}).get("TimeInfos") or {}).get("Times") or [] for entry in data]
    return [t for some in times if isinstance(some, list) for t in some if isinstance(t, str)]


def _hour(time: str) -> Optional[int]:
    hour, colon, _ = time.strip().partition(":")
    try:
        return int(hour) if colon and 0 <= int(hour) <= 23 else None
    except ValueError:
        return None


def line_trips_per_hour(db: Session, line_code: str, day: date) -> Optional[List[int]]:
    """Departures per hour of both directions together, None without a stored timetable.

    Only the two ends of the line count: at the stations between them every train would count again. An end can list one
    train under several directions, so each time counts once per end.
    """
    line_code = (line_code or "").strip()
    counts = [0] * 24
    # The forecasts have one M1, the topology its two branches.
    for code in ("M1A", "M1B") if line_code == "M1" else (line_code,):
        stations: List[Dict] = sorted((metro_service.get_line(code) or {}).get("stations") or [], key=lambda s: s.get("order", 0))
        for station in (stations[0], stations[-1]) if stations else ():
            directions = [d["id"] for d in station.get("directions") or [] if d.get("id") is not None]
            if station.get("id") is None:
                continue
            for time in {t for d in directions for t in _stored_times(db, int(station["id"]), int(d), day)}:
                hour = _hour(time)
                if hour is not None:
                    counts[hour] += 1
    return counts if any(counts) else None
