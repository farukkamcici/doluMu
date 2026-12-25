"""The bus trips people's occupancy is measured against: İETT's real timetables, counted per hour by the app API.

The forecasts themselves (`daily_forecasts`) keep the calculation they always had, for buses one trip an hour. Nothing here
changes them: the trips lie in a table of their own, and the two meet when a forecast is read (routers/forecast.py).
"""

import logging
from collections import Counter
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..istanbul import today_istanbul
from ..models import DailyForecast, PlannedTrips
from ..state import get_capacity_store
from .notifier import _app_api
from .store import crowd_level

logger = logging.getLogger(__name__)

# The ten codes of the Metrobüs. A new one must be added here.
METROBUS = ("34", "34A", "34AS", "34B", "34BZ", "34C", "34G", "34T", "34U", "34Z")
# Without the trips of one of these the capacity would be too small, so all codes keep the stored capacity and percent. Each of the
# eight runs 8 to 53% of all trips in its busiest hour; for 34T and 34U İETT lists no timetable at all (2026-12-24).
METROBUS_NEEDED = frozenset(METROBUS) - {"34T", "34U"}
# The riders of the whole Metrobüs are booked on these two, so the forecast of another code is of nobody or of a few strays:
# 34G has 1,634 trips on a weekday and 290 riders. Such a code shows the forecast of line 34.
METROBUS_COUNTED = frozenset({"34", "34A"})
# From this many trips in an hour a forecast of nobody is a gap in the data, not an empty bus. On 25 and 26 December 2026 the forecast
# was under half a rider in 8% of the hours of all other bus lines with one trip, 3% with two, 2% with three, 1% with four, and in
# 9 of 6,000 with five or more. Island and village lines with a few trips are really that quiet and stay below it.
MANY_TRIPS = 5


def _is_day(trips) -> bool:
    return isinstance(trips, list) and len(trips) == 24 and all(n is None or (type(n) is int and n >= 0) for n in trips)


def _trips_of(day: date) -> Dict[str, List[Optional[int]]]:
    """The app API's answer by line. An answer for another day, or one that knows hardly any line, is none."""
    answer = _app_api(f"/trips?date={day.isoformat()}")
    lines = answer["lines"]
    if answer["date"] != day.isoformat() or not lines or not all(map(_is_day, lines.values())):
        raise ValueError(f"no usable trips for {day}")
    known = sum(any(n is not None for n in trips) for trips in lines.values())
    if known < len(lines) / 2:  # normally all: a line is only in the answer because its timetable was read
        raise ValueError(f"trips of only {known} of {len(lines)} lines for {day}")
    return lines


def refresh_planned_trips() -> None:
    """Today's and tomorrow's trips. Every hour: what one run misses the next one gets, and tomorrow is there a day ahead.

    A run that gets no answer, or a strange one, leaves what is stored. A line that a good answer leaves out is not known any more:
    its earlier row becomes one of unknown hours. Written like the others, not deleted, to keep the one order.

    Two processes may run it at once (a deploy starts the new one before the old one ends): each row is written in one statement,
    and in the same order, so neither waits for the other in a circle.
    """
    db = SessionLocal()
    try:
        for day in (today_istanbul(), today_istanbul() + timedelta(days=1)):
            lines = _trips_of(day)
            stored = {line for (line,) in db.query(PlannedTrips.line_name).filter(PlannedTrips.date == day)}
            rows = {**dict.fromkeys(stored, [None] * 24), **lines}
            insert = (sqlite if db.get_bind().dialect.name == "sqlite" else postgresql).insert(PlannedTrips)  # SQLite in the tests
            db.execute(
                insert.on_conflict_do_update(index_elements=["line_name", "date"], set_={"trips": insert.excluded.trips}),
                [{"line_name": line, "date": day, "trips": trips} for line, trips in sorted(rows.items())],
            )
            db.commit()
            logger.info("Planned trips for %s: %d lines", day, len(lines))
    finally:
        db.close()


def _metrobus(db: Session, day: date) -> Tuple[Dict[str, List[Optional[int]]], List[Optional[int]], Counter]:
    """The trips of each code, and by hour, of all codes together, the capacity (None: unknown) and the riders."""
    vehicle = {code: get_capacity_store().get_capacity_meta(code).expected_capacity_weighted_int for code in METROBUS}
    rows = {row.line_name: row.trips for row in db.query(PlannedTrips).filter(PlannedTrips.date == day, PlannedTrips.line_name.in_(METROBUS))}
    capacity = []
    for hour in range(24):
        known = {code: row[hour] for code, row in rows.items() if row[hour] is not None}
        capacity.append(sum(n * vehicle[code] for code, n in known.items()) if METROBUS_NEEDED <= known.keys() else None)
    riders = Counter()
    for row in db.query(DailyForecast).filter(DailyForecast.date == day, DailyForecast.line_name.in_(METROBUS)):
        riders[row.hour] += row.predicted_value
    return rows, capacity, riders


def forecast_line(line: str) -> str:
    """The line under whose name the riders of `line` are counted."""
    return "34" if line in METROBUS and line not in METROBUS_COUNTED else line


def by_planned_trips(db: Session, line: str, forecasts: List[DailyForecast], day: date) -> Dict[int, Dict]:
    """By hour, those of the values that depend on the trips which are known. For what is missing the stored values hold.
    `forecasts` are those of `forecast_line(line)`.

    The riders are the forecast's, with two exceptions. Where many trips leave and the forecast is of nobody, they are unknown
    (None): people would read "quiet". Where a code that shows the riders of line 34 has no trip itself, it has none.

    In an hour in which nothing leaves there is no capacity to measure against, so the occupancy is unknown, not full.

    The Metrobüs counts as one line. Its riders are booked on two of its ten codes, 34 and 34A (İETT's daily journeys never had
    another), whichever bus they take: 34 has 130 trips on a weekday and 650,000 riders, 34G 1,634 trips and hardly any.
    So each code shows the riders of all of them by the capacity of all of them: one capacity, one percent, or for all the stored ones.
    The trips stay each code's own (None: it has no timetable), because people wait for that code: on a weekday no 34A leaves from
    10:00 to 13:59 while 240 others do, and such an hour must not be advised. So they hold also when the capacity is unknown.
    """
    if line in METROBUS:
        rows, capacity, riders = _metrobus(db, day)
        trips = rows.get(line, [None] * 24)
    else:
        own = db.get(PlannedTrips, (line, day))
        trips = own.trips if own else [None] * 24
        capacity = None
        riders = {f.hour: f.predicted_value for f in forecasts}

    values = {}
    for forecast in forecasts:
        hour, planned = forecast.hour, trips[forecast.hour]
        shown = {}
        if planned == 0 and forecast_line(line) != line:
            shown = {"predicted_value": 0.0}
        elif planned is not None and planned >= MANY_TRIPS and (forecast.predicted_value or 0) < 0.5:
            shown = {"predicted_value": None}
        if not forecast.vehicle_capacity or (capacity[hour] if capacity else planned) is None:
            if planned is not None:
                values[hour] = {"trips_per_hour": planned, **shown}
            continue
        seats = capacity[hour] if capacity else planned * forecast.vehicle_capacity
        rate = riders[hour] / seats if seats else None
        values[hour] = {
            "trips_per_hour": planned,
            "max_capacity": seats,
            "occupancy_pct": None if rate is None else min(100, round(rate * 100)),
            "crowd_level": "Unknown" if rate is None else crowd_level(rate),
            **shown,
        }
    return values
