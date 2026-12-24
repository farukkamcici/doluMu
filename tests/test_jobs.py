"""Offline checks of the nightly jobs: a run that brought nothing counts as failed, and the health answer says so."""

import logging
import os
from datetime import date, datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Importing the database models constructs an engine. No DB is contacted.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api import scheduler as jobs
    from src.api.db import get_db
    from src.api.istanbul import ISTANBUL
    from src.api.models import Base, DailyForecast, JobExecution, PlannedTrips, TransportLine
    from src.api.routers import bus_history, health
    from src.api.services import batch_forecast

NIGHTLY = ("daily_forecast", "cleanup_old_forecasts", "data_quality_check")
WATCHED = (*NIGHTLY, "planned_trips")


class JobTests(TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            db.add_all(TransportLine(line_name=f"L{i:02}", transport_type_id=1) for i in range(40))
            db.commit()
        for target, name, value in (
            (jobs, "SessionLocal", self.session),
            (batch_forecast, "SessionLocal", self.session),
            (jobs.scheduler, "add_job", self.add_job),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_job(self, *_, **options):
        self.added = options
        return type("Job", (), {"id": "retry"})

    def log(self, job_type):
        with self.session() as db:
            row = db.query(JobExecution).filter(JobExecution.job_type == job_type).order_by(JobExecution.id.desc()).first()
            db.expunge_all()
            return row

    def test_a_start_that_is_due_at_once_does_not_misfire_on_a_utc_host(self):
        for start in (jobs.trigger_forecast_now, jobs.trigger_cleanup_now, jobs.trigger_quality_check_now):
            start()
            self.assertLess(abs(self.added["run_date"] - datetime.now(timezone.utc)), timedelta(seconds=5))
        with patch.object(jobs, "run_daily_forecast_job", return_value={"status": "failed"}), self.assertRaises(Exception):
            jobs.generate_daily_forecast()
        self.assertGreater(self.added["run_date"], datetime.now(timezone.utc))

    def test_a_failed_forecast_reaches_the_scheduler(self):
        with patch.object(jobs, "run_daily_forecast_job", return_value={"status": "failed", "error": "x"}), self.assertRaises(Exception):
            jobs.generate_daily_forecast()

    def test_a_forecast_run_that_made_nothing_fails(self):
        class Store:
            get_calendar_features = staticmethod(lambda _: {"year": 2026})
            get_batch_historical_lags = staticmethod(lambda *_: {"seasonal": {}, "fallback": {}})
            get_fallback_stats = staticmethod(dict)

        capacity = type("C", (), {"get_capacity_meta": lambda *_: type("M", (), {"expected_capacity_weighted_int": 1})})()
        with patch.object(batch_forecast, "fetch_daily_weather_data_sync", return_value={}):
            result = batch_forecast.run_daily_forecast_job(None, Store, None, date(2026, 12, 23), 2, capacity_store=capacity)
        self.assertEqual((result["status"], self.log("daily_forecast").status), ("failed", "FAILED"))

    def forecasts(self, *offsets):
        with self.session() as db:
            for offset in offsets:
                db.bulk_insert_mappings(DailyForecast, [
                    {"line_name": f"L{i}", "date": date.today() + timedelta(days=offset), "hour": h, "predicted_value": 1.0,
                     "occupancy_pct": 1, "crowd_level": "Low", "max_capacity": 1} for i in range(420) for h in range(24)])
            db.commit()

    def test_the_quality_check_fails_on_a_missing_day_and_keeps_what_it_found(self):
        self.forecasts(-1, 0)
        with self.assertRaises(RuntimeError):
            jobs.data_quality_check()
        row = self.log("data_quality_check")
        self.assertEqual((row.status, row.job_metadata["total_issues"]), ("FAILED", 1))

    def test_the_quality_check_passes_with_the_days_the_forecast_makes(self):
        self.forecasts(-1, 0, 1)
        jobs.data_quality_check()
        row = self.log("data_quality_check")
        self.assertEqual((row.status, row.job_metadata["total_issues"]), ("SUCCESS", 0))

    def client(self):
        app = FastAPI()
        app.include_router(health.router, prefix="/api")
        app.include_router(bus_history.router, prefix="/api")
        app.dependency_overrides[get_db] = lambda: self.session()
        return TestClient(app)

    def failing(self):
        # At noon, long after the start.
        now = datetime.combine(date.today(), datetime.min.time(), ISTANBUL).replace(hour=12)
        due = health.trips_due
        with patch.object(health, "last_night", return_value=date.today()), patch.object(health, "STARTED", now - timedelta(days=1)), \
                patch.object(health, "trips_due", lambda: due(now)):
            answer = self.client().get("/api/health/jobs")
        self.assertEqual(answer.status_code, 503 if answer.json()["failing"] else 200)
        return answer.json()["failing"]

    def trips(self, *offsets, trips=(1,) * 24):
        with self.session() as db:
            db.add_all(PlannedTrips(line_name="L1", date=date.today() + timedelta(days=offset), trips=list(trips)) for offset in offsets)
            db.commit()

    def test_health_names_the_jobs_whose_work_is_missing(self):
        self.assertEqual(self.failing(), sorted(WATCHED))
        self.forecasts(-1, 0, 1)
        jobs.cleanup_old_forecasts()
        self.assertEqual(self.failing(), ["planned_trips"])
        self.trips(0)
        self.assertEqual(self.failing(), ["planned_trips"])  # tomorrow's are due a day ahead
        self.trips(1)
        self.assertEqual(self.failing(), [])
        with self.session() as db:
            db.query(DailyForecast).filter(DailyForecast.date > date.today()).delete()
            db.commit()
        self.assertEqual(self.failing(), ["daily_forecast", "data_quality_check"])

    def test_health_is_red_when_the_trips_of_all_lines_are_unknown(self):
        self.forecasts(-1, 0, 1)
        jobs.cleanup_old_forecasts()
        self.trips(0, 1, trips=[None] * 24)
        self.assertEqual(self.failing(), ["planned_trips"])

    def test_health_asks_for_the_trips_the_hourly_run_can_have_brought(self):
        day = date(2026, 12, 23)
        with patch.object(health, "STARTED", datetime(2026, 12, 23, 0, 5, tzinfo=ISTANBUL)):
            for hour, minute, due in ((0, 6, set()), (0, 15, {day}), (1, 59, {day}), (2, 0, {day, day + timedelta(days=1)})):
                self.assertEqual(health.trips_due(datetime(2026, 12, 23, hour, minute, tzinfo=ISTANBUL)), due, (hour, minute))

    def test_health_does_not_count_work_for_other_days(self):
        self.forecasts(-9, -8)
        self.trips(-9, -8)
        with self.session() as db:
            for job in NIGHTLY:
                db.add(JobExecution(job_type=job, status="SUCCESS", start_time=datetime.now(), target_date=date.today() - timedelta(days=9)))
            db.commit()
        self.assertEqual(self.failing(), sorted(WATCHED))

    def test_health_gives_the_night_until_six(self):
        for hour, minute, day in ((5, 59, 22), (6, 0, 23)):
            now = datetime(2026, 12, 23, hour, minute, tzinfo=ISTANBUL)
            self.assertEqual(health.last_night(now), date(2026, 12, day))

    def test_the_cleanup_takes_the_trips_of_the_days_it_deletes_and_no_others(self):
        self.forecasts(-9, -3)
        self.trips(-9, -3, 0, 1)
        jobs.cleanup_old_forecasts()
        with self.session() as db:
            self.assertEqual([(day - date.today()).days for (day,) in db.query(PlannedTrips.date).order_by(PlannedTrips.date)], [-3, 0, 1])

    def test_the_cleanup_takes_old_trips_also_when_no_forecast_is_old(self):
        self.trips(-9, 0)
        jobs.cleanup_old_forecasts()
        with self.session() as db:
            self.assertEqual([day for (day,) in db.query(PlannedTrips.date)], [date.today()])

    def test_nothing_is_left_that_reads_the_dead_trip_archive(self):
        self.assertEqual(self.client().get("/api/bus/500T/history").status_code, 404)
        self.assertNotIn("bus_line_days", Base.metadata.tables)
        self.assertNotIn("iett_archive_sync", jobs.job_stats)

    def test_nothing_is_left_that_asks_for_timetables(self):
        started = {}
        with patch.object(jobs.scheduler, "add_job", lambda *_, **options: started.update({options["id"]: options})), \
                patch.object(jobs.scheduler, "start"), patch.object(jobs.scheduler, "get_jobs", return_value=[]):
            jobs.start_scheduler()
        self.assertEqual(list(started), ["daily_forecast", "cleanup_old_forecasts", "data_quality_check", "planned_trips", "notify_alarms", "notify_status", "notify_prune"])
        # The trips are counted by the app API; the first are there right after a deploy, also when the start takes a while.
        self.assertLess(abs(started["planned_trips"]["next_run_time"] - datetime.now(timezone.utc)), timedelta(seconds=5))
        self.assertGreater(started["planned_trips"]["misfire_grace_time"], 60)
        self.assertEqual(sorted(jobs.job_stats), sorted(NIGHTLY))
        self.assertLessEqual({"metro_schedules", "bus_schedules"}, Base.metadata.tables.keys())  # the forecasts read them
