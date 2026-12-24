"""People see the occupancy by the trips that really run; what is stored, forecast and old calculation alike, stays as it is."""

import logging
import os
from datetime import date, timedelta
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

TODAY = today_istanbul()
TOMORROW = TODAY + timedelta(days=1)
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
            db.add_all(TransportLine(line_name=name, transport_type_id=kind) for name, kind in {"500T": 1, "15F": 1, "M7": 2, "34": 1, "34G": 1, "340": 1}.items())
            db.add_all(
                DailyForecast(line_name=line, date=day, hour=hour, predicted_value=RIDERS, vehicle_capacity=100, **STORED)
                for line in ("500T", "15F", "M7", "34", "34G", "340") for day in (TODAY, TOMORROW) for hour in range(24)
            )
            db.commit()
        patcher = patch.object(planned_trips, "SessionLocal", self.session)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = FastAPI()
        app.include_router(forecast.router)
        app.dependency_overrides[get_db] = lambda: self.session()
        self.client = TestClient(app)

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

    def test_the_metrobus_is_measured_as_one_line(self):
        self.plan("34", trips=[1, 0, 0, None] + [5] * 20)
        self.plan("34G", trips=[4, 5, 0, 5] + [15] * 20)
        self.plan("34BZ", trips=[5, 5, 0, 5] + [20] * 20)  # has trips, but no forecast
        self.plan("340", trips=[50] * 24)  # another line
        rows, stored = self.shown("34"), self.shown("34", trips="stored")
        self.assertEqual(rows, self.shown("34G"))
        self.assertEqual(self.values(rows[0]), (10, 1000, 50, "Medium"))  # 2 × 250 riders
        self.assertEqual(self.values(rows[1]), (10, 1000, 50, "Medium"))  # also when none of them is a 34
        self.assertEqual(self.values(rows[2]), (0, 0, None, "Unknown"))
        self.assertEqual(rows[3], stored[3])  # one of them is unknown
        self.assertEqual(self.values(rows[4]), (40, 4000, 12, "Low"))
        self.assertEqual({row["predicted_value"] for row in rows}, {RIDERS})
        self.assertEqual(self.values(self.shown("340")[4]), (50, 5000, 5, "Low"))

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

    def refresh(self, answer):
        """`answer` by date, or for every date; the paths that were asked for."""
        asked = []

        def app_api(path):
            asked.append(path)
            found = answer.get(path[-10:]) if isinstance(answer, dict) else answer
            if isinstance(found, Exception):
                raise found
            return {"date": path[-10:], "lines": found}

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
        self.assertEqual(stored, {("500T", TODAY): two, ("15F", TODAY): one, ("500T", TOMORROW): TRIPS})

    def test_a_run_without_a_usable_answer_fails_and_leaves_what_is_stored(self):
        self.plan()
        for bad in (requests.ConnectionError(), {}, {"500T": [1] * 23}, {"500T": [1] * 25}, {"500T": [-1] * 24}, {"500T": [1.5] * 24}, {"500T": "1" * 24}):
            asked, stored = self.refresh(bad if isinstance(bad, Exception) else {str(TODAY): bad, str(TOMORROW): bad})
            self.assertEqual((asked[-1], stored), ("failed", {("500T", TODAY): TRIPS}), bad)
