"""The bus trips people's occupancy is measured against: İETT's real timetables, counted per hour by the app API.

The forecasts themselves (`daily_forecasts`) keep the calculation they always had, for buses one trip an hour. Nothing here
changes them: the trips lie in a table of their own, and the two meet when a forecast is read (routers/forecast.py).
"""

import json
import logging
import re
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..istanbul import today_istanbul
from ..models import DailyForecast, PlannedTrips
from ..state import get_capacity_store, get_feature_store
from .notifier import _app_api
from .store import crowd_level

logger = logging.getLogger(__name__)

# The ten codes of the Metrobüs. A new one must be added here.
METROBUS = ("34", "34A", "34AS", "34B", "34BZ", "34C", "34G", "34T", "34U", "34Z")
# Without the trips of one of these the capacity would be too small, so all codes keep the stored capacity and percent. Each of the
# eight runs 8 to 53% of all trips in its busiest hour; for 34T and 34U İETT lists no timetable at all (2026-12-24).
METROBUS_NEEDED = frozenset(METROBUS) - {"34T", "34U"}

ROUTES = Path(__file__).parents[3] / "frontend" / "public" / "data" / "bus_routes"
# For a line without a route file. Of the 732 lines with one and a timetable, one needs longer (2026-12-25).
LONGEST_RUN = 240
# Trips of the day before leave until 05:45 (25G).
NIGHT_HOURS = 7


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


@lru_cache(maxsize=None)
def run_minutes(line: str) -> int:
    """Planned minutes from the first stop to the last, of the line's longest route."""
    try:
        name = re.sub(r"[^A-Za-z0-9-]", lambda c: f"_{ord(c[0]):x}", line)  # as in frontend/scripts/build-bus-routes.mjs
        seconds = max(v["durationS"] for v in json.loads((ROUTES / f"{name}.json").read_text())["variants"])
    except (OSError, ValueError, KeyError, TypeError):
        seconds = 0
    return -(-seconds // 60) or LONGEST_RUN


def _is_holiday(day: date) -> bool:
    """A day the calendar does not know counts as one: its trips could be an estimate."""
    return bool(get_feature_store().get_calendar_features(day.isoformat()).get("is_holiday", 1))


def _known_trips(db: Session, line: str, day: date) -> List[Optional[int]]:
    """The trips of a day, None also where a 0 does not say that nothing leaves.

    On a public holiday the trips are an estimate (the Sunday timetable), and so are those of the night after it. And 34 stands for the
    whole Metrobüs on the boards and in the riders booked on it, while others of its codes run.
    """
    row = db.get(PlannedTrips, (line, day))
    if not row:
        return [None] * 24
    if 0 not in row.trips:
        return row.trips
    if line == "34" or _is_holiday(day):
        return [n or None for n in row.trips]
    if 0 in row.trips[:NIGHT_HOURS] and _is_holiday(day - timedelta(days=1)):
        return [n or None for n in row.trips[:NIGHT_HOURS]] + row.trips[NIGHT_HOURS:]
    return row.trips


def _on_the_road(trips: List[Optional[int]], before: List[Optional[int]], run: int) -> List[Optional[bool]]:
    """By hour, whether a bus of the line is on its way: one that left in it, or earlier and may not have arrived. None: not known."""
    back = (run + 59) // 60  # one that left at 9:59 and needs 61 minutes is still on its way at 11:00
    both = before + trips
    windows = [both[24 + hour - back : 25 + hour] for hour in range(24)]
    return [True if any(window) else None if None in window else False for window in windows]


def by_planned_trips(db: Session, line: str, forecasts: List[DailyForecast], day: date) -> Dict[int, Dict]:
    """By hour, those of the four values that depend on the trips which are known. For what is missing the stored values hold.

    In an hour in which nothing leaves there is no capacity to measure against, so the occupancy is unknown, not full.

    The Metrobüs counts as one line. Its riders are booked on two of its ten codes, 34 and 34A (İETT's daily journeys never had
    another), whichever bus they take: 34 has 130 trips on a weekday and 650,000 riders, 34G 1,634 trips and hardly any.
    So each code shows the riders of all of them by the capacity of all of them: one capacity, one percent, or for all the stored ones.
    The trips stay each code's own (None: it has no timetable), because people wait for that code: on a weekday no 34A leaves from
    10:00 to 13:59 while 240 others do, and such an hour must not be advised. So they hold also when the capacity is unknown.

    `runs` is what the screens go by: only where it is False they say that there is no service. A 0 that does not mean that (`_known_trips`)
    is shown as unknown, but still counts for the capacity.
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
        if not forecast.vehicle_capacity or (capacity[hour] if capacity else planned) is None:
            if planned is not None:
                values[hour] = {"trips_per_hour": planned}
            continue
        seats = capacity[hour] if capacity else planned * forecast.vehicle_capacity
        rate = riders[hour] / seats if seats else None
        values[hour] = {
            "trips_per_hour": planned,
            "max_capacity": seats,
            "occupancy_pct": None if rate is None else min(100, round(rate * 100)),
            "crowd_level": "Unknown" if rate is None else crowd_level(rate),
        }

    run = run_minutes(line)
    known = _known_trips(db, line, day)
    runs = _on_the_road(known, _known_trips(db, line, day - timedelta(days=1)), run)
    for forecast in forecasts:
        hour = forecast.hour
        shown = values.setdefault(hour, {})
        shown.update(runs=runs[hour], run_minutes=run)
        if trips[hour] == 0 and known[hour] is None:
            shown["trips_per_hour"] = None
    return values
