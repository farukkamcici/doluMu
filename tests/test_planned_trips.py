"""People see the occupancy by the trips that really run; what is stored, forecast and old calculation alike, stays as it is."""

import logging
import os
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Importing the database models constructs an engine. No DB is contacted.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api.db import get_db
    from src.api.istanbul import today_istanbul
    from src.api.models import Base, DailyForecast, PlannedTrips, TransportLine
    from src.api.routers import forecast
    from src.api.services import planned_trips
    from src.api.state import AppState

TODAY = today_istanbul()
TOMORROW = TODAY + timedelta(days=1)
VEHICLE = {"34A": 200}  # a bus of 34A is twice as large here
RIDERS = 250.0  # in every hour
STORED = {"occupancy_pct": 100, "crowd_level": "Very High", "max_capacity": 100, "trips_per_hour": 1}
#        unknown  none  full    high   low
TRIPS = [None] + [0] + [2] + [4] + [10] * 20


class PlannedTripsTests(TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            db.add_all(TransportLine(line_name=name, transport_type_id=kind) for name, kind in {"500T": 1, "15F": 1, "M7": 2, "34": 1, "34A": 1, "34T": 1, "340": 1}.items())
            db.add_all(
                DailyForecast(line_name=line, date=day, hour=hour, predicted_value=RIDERS, vehicle_capacity=100, **STORED)
                for line in ("500T", "15F", "M7", "34", "34A", "34T", "340") for day in (TODAY, TOMORROW) for hour in range(24)
            )
            db.commit()
        patcher = patch.object(planned_trips, "SessionLocal", self.session)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = FastAPI()
        app.include_router(forecast.router)
        app.dependency_overrides[get_db] = lambda: self.session()
        self.client = TestClient(app)
        store = SimpleNamespace(get_capacity_meta=lambda code: SimpleNamespace(expected_capacity_weighted_int=VEHICLE.get(code, 100)))
        patcher = patch.object(AppState, "capacity_store", store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def plan(self, line="500T", day=TODAY, trips=TRIPS):
        with self.session() as db:
            db.add(PlannedTrips(line_name=line, date=day, trips=trips))
            db.commit()

    def shown(self, line="500T", day=TODAY, **params):
        answer = self.client.get(f"/forecast/{line}", params={"target_date": day.isoformat(), **params})
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    @staticmethod
    def values(row):
        return row["trips_per_hour"], row["max_capacity"], row["occupancy_pct"], row["crowd_level"]

    def test_the_occupancy_is_the_forecast_by_the_capacity_of_the_trips(self):
        self.plan()
        rows = self.shown()
        self.assertEqual(self.values(rows[2]), (2, 200, 100, "Very High"))  # 125%, and never over 100
        self.assertEqual(self.values(rows[3]), (4, 400, 62, "High"))
        self.assertEqual(self.values(rows[4]), (10, 1000, 25, "Low"))
        self.assertEqual({(row["predicted_value"], row["in_service"], row["vehicle_capacity"]) for row in rows}, {(RIDERS, True, 100)})

    def metrobus(self, **trips):
        """The plan of all codes İETT has a timetable for: one trip an hour, but `trips` by code (None: no row at all)."""
        for code in planned_trips.METROBUS_NEEDED:
            if trips.get(f"_{code}", 1) is not None:
                self.plan(code, trips=trips.get(f"_{code}", [1] * 24))

    def test_the_metrobus_has_one_capacity_and_one_percent(self):
        others = len(planned_trips.METROBUS_NEEDED) - 2
        self.metrobus(_34=[2] * 24, _34A=[3] * 23 + [0])
        self.plan("340", trips=[50] * 24)  # another line
        rows = self.shown("34")
        # 100 seats in a bus, 200 in one of 34A; the riders of the three codes with a forecast.
        self.assertEqual(self.values(rows[0]), (2, others * 100 + 800, round(75000 / (others * 100 + 800)), "Medium"))
        self.assertEqual(rows[23]["max_capacity"], others * 100 + 200)
        for code, own in {"34A": [3] * 23 + [0], "34T": [None] * 24}.items():  # its own trips; 34T has no timetable
            shown = self.shown(code)
            self.assertEqual([self.values(row)[1:] for row in shown], [self.values(row)[1:] for row in rows])
            self.assertEqual([row["trips_per_hour"] for row in shown], own)
        self.assertEqual({row["predicted_value"] for row in rows}, {RIDERS})
        self.assertEqual(self.values(self.shown("340")[4]), (50, 5000, 5, "Low"))

    # İETT's weekday timetable read on 24 December 2026, 09:00 to 14:59: no 34A leaves from 10:00 to 13:59, others do.
    REAL = {
        "34": [14, 0, 0, 2, 1, 12], "34A": [17, 0, 0, 0, 0, 0], "34AS": [87, 65, 68, 66, 72, 58], "34B": [4, 0, 0, 0, 0, 2],
        "34BZ": [81, 72, 73, 71, 62, 55], "34C": [32, 26, 29, 25, 27, 24], "34G": [67, 77, 70, 84, 79, 86], "34Z": [0, 0, 0, 0, 0, 17],
    }

    def test_each_metrobus_code_shows_its_own_departures(self):
        real = self.REAL
        self.metrobus(**{f"_{code}": [1] * 9 + trips + [1] * 9 for code, trips in real.items()})
        rows, line_34 = self.shown("34A")[9:15], self.shown("34")[9:15]
        self.assertEqual([row["trips_per_hour"] for row in rows], real["34A"])
        self.assertEqual([row["trips_per_hour"] for row in line_34], real["34"])
        # 100 seats in a bus, 200 in one of 34A.
        self.assertEqual([row["max_capacity"] for row in rows], [31900, 24000, 24000, 24800, 24100, 25400])
        self.assertEqual([self.values(row)[1:] for row in rows], [self.values(row)[1:] for row in line_34])
        self.assertNotIn(None, [row["occupancy_pct"] for row in rows])

    def test_the_own_departures_hold_when_another_code_is_missing(self):
        """Without 34G the capacity is unknown, but that no 34A leaves is not: such an hour must not look like one with a trip."""
        self.metrobus(**{f"_{code}": [1] * 9 + trips + [1] * 9 for code, trips in self.REAL.items()} | {"_34G": None})
        for code in ("34", "34A"):
            rows, stored = self.shown(code), self.shown(code, trips="stored")
            self.assertEqual([row["trips_per_hour"] for row in rows[9:15]], self.REAL[code])
            self.assertEqual([self.values(row)[1:] for row in rows], [self.values(row)[1:] for row in stored])
        self.assertEqual(self.shown("34T"), self.shown("34T", trips="stored"))  # its own trips are unknown

    def test_the_departures_hold_without_the_capacity_of_a_vehicle(self):
        self.plan()
        with self.session() as db:
            db.query(DailyForecast).update({"vehicle_capacity": None})
            db.commit()
        self.assertEqual([row["trips_per_hour"] for row in self.shown()], [1] + TRIPS[1:])  # the first is unknown: stored
        self.assertEqual({self.values(row)[1:] for row in self.shown()}, {(100, 100, "Very High")})

    def test_a_metrobus_code_with_unknown_trips_leaves_all_codes_with_the_stored_capacity(self):
        self.metrobus(_34G=[None] + [1] * 23)
        for code in ("34", "34A", "34T"):
            rows, stored = self.shown(code), self.shown(code, trips="stored")
            self.assertEqual(rows[0], stored[0])  # that hour
            self.assertNotEqual(rows[1], stored[1])

    def test_so_does_a_metrobus_code_that_is_missing(self):
        self.metrobus(_34G=None)
        for code in ("34", "34A", "34T"):
            self.assertEqual(self.shown(code), self.shown(code, trips="stored"))

    def test_the_trips_of_a_code_without_a_timetable_count_as_soon_as_it_has_one(self):
        self.metrobus()
        before = self.shown("34")[4]["max_capacity"]
        self.plan("34T", trips=[None] * 4 + [6] * 20)
        rows = self.shown("34")
        self.assertEqual((rows[3]["max_capacity"], rows[4]["max_capacity"]), (before, before + 600))
        self.assertEqual([row["trips_per_hour"] for row in self.shown("34T")[3:5]], [None, 6])

    def riders(self, line, values):
        """The forecast of `line`, by hour."""
        with self.session() as db:
            for hour, value in enumerate(values):
                db.query(DailyForecast).filter_by(line_name=line, date=TODAY, hour=hour).update({"predicted_value": value})
            db.commit()

    def test_a_metrobus_code_whose_riders_are_counted_under_34_shows_the_forecast_of_34(self):
        rush = [1000.0 * (hour + 1) for hour in range(24)]
        self.riders("34", rush)
        self.riders("34T", [0.0] * 24)
        self.metrobus()
        self.plan("34T", trips=[114] * 23 + [0])
        shown = self.shown("34T")
        self.assertEqual([row["predicted_value"] for row in shown], rush[:23] + [0.0])  # nobody rides where it has no trip
        self.assertEqual([self.values(row)[1:] for row in shown], [self.values(row)[1:] for row in self.shown("34")])
        self.assertEqual({row["predicted_value"] for row in self.shown("34A")}, {RIDERS})  # counted under its own name
        self.assertEqual({row["predicted_value"] for row in self.shown("34T", trips="stored")}, {0.0})

    def test_it_does_so_without_any_timetable(self):
        self.riders("34", [9000.0] * 24)
        self.riders("34T", [0.0] * 24)
        self.assertEqual({row["predicted_value"] for row in self.shown("34T")}, {9000.0})

    def test_many_trips_and_a_forecast_of_nobody_are_unknown_riders(self):
        many = planned_trips.MANY_TRIPS
        self.riders("500T", [0.0, 0.4, 0.5, 0.0, 0.0, 0.0])
        self.plan(trips=[many, many, many, many - 1, 0, None] + [many] * 18)
        self.assertEqual([row["predicted_value"] for row in self.shown()], [None, None, 0.5, 0.0, 0.0, 0.0] + [RIDERS] * 18)
        with self.session() as db:  # also when the capacity of a vehicle is missing
            db.query(DailyForecast).update({"vehicle_capacity": None})
            db.commit()
        self.assertEqual([row["predicted_value"] for row in self.shown()][:4], [None, None, 0.5, 0.0])

    def test_an_hour_without_a_trip_has_no_occupancy_and_breaks_nothing(self):
        self.plan()
        self.assertEqual(self.values(self.shown()[1]), (0, 0, None, "Unknown"))

    def test_what_is_unknown_shows_what_it_showed_before(self):
        self.plan()
        before = tuple(STORED[key] for key in ("trips_per_hour", "max_capacity", "occupancy_pct", "crowd_level"))
        self.assertEqual(self.values(self.shown()[0]), before)  # one hour
        for line, day in (("15F", TODAY), ("500T", TOMORROW)):  # the line, the day
            self.assertEqual({self.values(row) for row in self.shown(line, day)}, {before})

    def test_a_metro_line_never_changes(self):
        before = self.shown("M7")
        self.plan("M7")  # İETT's replacement buses have the line's code
        self.assertEqual(self.shown("M7"), before)

    def test_the_old_calculation_stays_stored_and_can_be_asked_for(self):
        before = self.shown()
        self.plan()
        self.assertNotEqual(self.shown(), before)
        self.assertEqual(self.shown(trips="stored"), before)
        with self.session() as db:
            for row in db.query(DailyForecast):
                self.assertEqual({key: getattr(row, key) for key in STORED}, STORED)

    answered = None  # the day the answer is for, if not the one asked

    def refresh(self, answer):
        """`answer` by date, or for every date; the paths that were asked for."""
        asked = []

        def app_api(path):
            asked.append(path)
            found = answer.get(path[-10:]) if isinstance(answer, dict) else answer
            if isinstance(found, Exception):
                raise found
            return {"date": self.answered or path[-10:], "lines": found}

        with patch.object(planned_trips, "_app_api", app_api):
            try:
                planned_trips.refresh_planned_trips()
            except (ValueError, requests.RequestException):
                asked.append("failed")
        with self.session() as db:
            return asked, {(row.line_name, row.date): row.trips for row in db.query(PlannedTrips)}

    def test_a_run_stores_today_and_tomorrow_in_istanbul_and_the_next_one_corrects_them(self):
        one, two = [1] * 24, [2] * 24
        asked, stored = self.refresh({str(TODAY): {"500T": one, "15F": one}, str(TOMORROW): {"500T": TRIPS}})
        self.assertEqual(asked, [f"/trips?date={TODAY}", f"/trips?date={TOMORROW}"])
        self.assertEqual(stored, {("500T", TODAY): one, ("15F", TODAY): one, ("500T", TOMORROW): TRIPS})
        _, stored = self.refresh({str(TODAY): {"500T": two}, str(TOMORROW): {"500T": TRIPS}})
        self.assertEqual(stored, {("500T", TODAY): two, ("15F", TODAY): [None] * 24, ("500T", TOMORROW): TRIPS})

    def test_a_line_that_a_good_answer_leaves_out_is_unknown_from_then_on(self):
        codes = {code: [2] * 24 for code in (*planned_trips.METROBUS_NEEDED, "500T")}
        self.refresh({str(TODAY): codes, str(TOMORROW): codes})
        self.assertNotEqual(self.shown("34"), self.shown("34", trips="stored"))
        without = {code: trips for code, trips in codes.items() if code not in ("34G", "500T")}
        self.refresh({str(TODAY): without, str(TOMORROW): codes})
        for line, own in {"500T": {}, "34": {"trips_per_hour": 2}, "34A": {"trips_per_hour": 2}}.items():  # 34G is needed for the capacity of all
            self.assertEqual(self.shown(line), [{**row, **own} for row in self.shown(line, trips="stored")])
            self.assertNotEqual(self.shown(line, TOMORROW), self.shown(line, TOMORROW, trips="stored"))  # each day by itself
        self.refresh({str(TODAY): codes, str(TOMORROW): codes})  # and known again when it is back
        self.assertEqual(self.shown("500T")[0]["trips_per_hour"], 2)

    def test_a_run_without_a_usable_answer_fails_and_leaves_what_is_stored(self):
        self.plan()
        for bad in (requests.ConnectionError(), {}, {"500T": [1] * 23}, {"500T": [1] * 25}, {"500T": [-1] * 24}, {"500T": [1.5] * 24}, {"500T": "1" * 24},
                    {"500T": [1] * 24, "15F": [None] * 24, "34": [None] * 24}):  # hardly any line is known
            asked, stored = self.refresh(bad if isinstance(bad, Exception) else {str(TODAY): bad, str(TOMORROW): bad})
            self.assertEqual((asked[-1], stored), ("failed", {("500T", TODAY): TRIPS}), bad)

    def test_an_answer_for_another_day_is_none(self):
        self.answered = str(TODAY - timedelta(days=1))
        asked, stored = self.refresh({str(TODAY): {"500T": [1] * 24}, str(TOMORROW): {"500T": [1] * 24}})
        self.assertEqual((asked[-1], stored), ("failed", {}))

    def test_some_lines_may_be_unknown(self):
        lines = {"500T": [1] * 24, "15F": [None] * 24}
        self.assertEqual(self.refresh({str(TODAY): lines, str(TOMORROW): lines})[1][("15F", TODAY)], [None] * 24)

    def test_a_row_that_another_process_wrote_meanwhile_is_no_failure(self):
        """The other process stores the same line after this one asked for it, and before it writes."""
        lines, theirs = {"500T": [1] * 24}, []
        original = planned_trips._is_day

        def other_process(trips):
            if not theirs:
                theirs.append(1)
                self.plan(trips=[7] * 24)
            return original(trips)

        with patch.object(planned_trips, "_is_day", other_process):
            asked, stored = self.refresh({str(TODAY): lines, str(TOMORROW): lines})
        self.assertNotIn("failed", asked)
        self.assertEqual(stored[("500T", TODAY)], [1] * 24)
