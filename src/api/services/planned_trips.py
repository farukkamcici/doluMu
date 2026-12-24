"""The bus trips people's occupancy is measured against: İETT's real timetables, counted per hour by the app API.

The forecasts themselves (`daily_forecasts`) keep the calculation they always had, for buses one trip an hour. Nothing here
changes them: the trips lie in a table of their own, and the two meet when a forecast is read (routers/forecast.py).
"""

import logging
import re
from collections import Counter
from datetime import date, timedelta
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..istanbul import today_istanbul
from ..models import DailyForecast, PlannedTrips
from .notifier import _app_api
from .store import crowd_level

logger = logging.getLogger(__name__)

METROBUS = re.compile(r"34[A-Z]{0,2}")  # as in the website's lines.ts


def _is_day(trips) -> bool:
    return isinstance(trips, list) and len(trips) == 24 and all(n is None or (type(n) is int and n >= 0) for n in trips)


def refresh_planned_trips() -> None:
    """Today's and tomorrow's trips. Every hour: what one run misses the next one gets, and tomorrow is there a day ahead.

    A run that gets no answer, or a strange one, leaves what is stored.
    """
    db = SessionLocal()
    try:
        for day in (today_istanbul(), today_istanbul() + timedelta(days=1)):
            lines = _app_api(f"/trips?date={day.isoformat()}")["lines"]
            if not lines or not all(map(_is_day, lines.values())):
                raise ValueError(f"no usable trips for {day}")
            stored = {row.line_name: row for row in db.query(PlannedTrips).filter(PlannedTrips.date == day)}
            for line, trips in lines.items():
                if line not in stored:
                    db.add(PlannedTrips(line_name=line, date=day, trips=trips))
                elif stored[line].trips != trips:
                    stored[line].trips = trips
            db.commit()
            logger.info("Planned trips for %s: %d lines", day, len(lines))
    finally:
        db.close()


def by_planned_trips(db: Session, line: str, forecasts: List[DailyForecast], day: date) -> Dict[int, Dict]:
    """By hour, the four values that depend on the trips. An hour whose trips are unknown is missing: the stored values hold.

    In an hour in which nothing leaves there is no capacity to measure against, so the occupancy is unknown, not full.

    The Metrobüs counts as one line. Its riders are booked on two of its ten codes, 34 and 34A (İETT's daily journeys never had
    another), whichever bus they take: 34 has 130 trips on a weekday and 700,000 riders, 34G 1,634 trips and hardly any.
    So each code shows the riders of all of them by the trips of all of them.
    """
    own = db.get(PlannedTrips, (line, day))
    if own is None:
        return {}
    trips, riders = own.trips, {f.hour: f.predicted_value for f in forecasts}
    if METROBUS.fullmatch(line):
        def codes(table):
            return [row for row in db.query(table).filter(table.date == day, table.line_name.like("34%")) if METROBUS.fullmatch(row.line_name)]

        trips = [None if None in hour else sum(hour) for hour in zip(*(row.trips for row in codes(PlannedTrips)))]
        riders = Counter()
        for row in codes(DailyForecast):
            riders[row.hour] += row.predicted_value

    values = {}
    for forecast in forecasts:
        planned = trips[forecast.hour]
        if planned is None or not forecast.vehicle_capacity:
            continue
        capacity = planned * forecast.vehicle_capacity
        rate = riders[forecast.hour] / capacity if capacity else None
        values[forecast.hour] = {
            "trips_per_hour": planned,
            "max_capacity": capacity,
            "occupancy_pct": None if rate is None else min(100, round(rate * 100)),
            "crowd_level": "Unknown" if rate is None else crowd_level(rate),
        }
    return values
