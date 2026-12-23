"""Offline checks of the nightly jobs: a run that brought nothing counts as failed, and the health answer says so."""

import logging
import os
from datetime import date, datetime, timedelta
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
    from src.api import scheduler as jobs
    from src.api.db import get_db
    from src.api.models import Base, DailyForecast, JobExecution, TransportLine
    from src.api.routers import bus_history, health
    from src.api.services import batch_forecast

LINES = 40
NIGHTLY = ("bus_schedule_prefetch", "metro_schedule_prefetch", "daily_forecast", "cleanup_old_forecasts", "data_quality_check")


class JobTests(TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            db.add_all(TransportLine(line_name=f"L{i:02}", transport_type_id=1) for i in range(LINES))
            db.commit()
        self.buses, self.metro = jobs.bus_schedule_cache_service, jobs.metro_schedule_cache_service
        pairs = [{"station_id": i, "direction_id": 1} for i in range(LINES)]
        for target, name, value in (
            (jobs, "SessionLocal", self.session),
            (batch_forecast, "SessionLocal", self.session),
            (jobs.scheduler, "add_job", lambda *_, **__: type("Job", (), {"id": "retry"})),
            (jobs.scheduler, "remove_job", lambda *_: None),
            (self.buses, "retry_backoff_seconds", 0),
            (self.metro, "retry_backoff_seconds", 0),
            (self.metro, "freeze_cache", False),
            (self.metro, "get_station_direction_pairs", lambda: pairs),
            (self.metro, "get_pair_metadata", lambda *_: {}),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for state in (jobs.bus_cache_state, jobs.metro_cache_state):
            before = dict(state)
            self.addCleanup(state.update, before)
        registry = patch("src.api.services.bus_schedule_cache.iett_registry.active_codes", return_value=None)
        registry.start()
        self.addCleanup(registry.stop)

    def log(self, job_type):
        with self.session() as db:
            row = db.query(JobExecution).filter(JobExecution.job_type == job_type).order_by(JobExecution.id.desc()).first()
            db.expunge_all()
            return row

    def test_lines_of_days_that_are_over_are_not_tried_again(self):
        jobs.bus_cache_state["pending_lines"] = {"L01|2026-10-20": {"line_code": "L01", "valid_for": "2026-10-20"}}
        jobs._set_pending_bus_lines([{"line_code": "L02", "valid_for": "2999-01-01"}])
        self.assertEqual(list(jobs.bus_cache_state["pending_lines"]), ["L02|2999-01-01"])

    def test_a_bus_run_without_any_timetable_fails_after_a_few_lines(self):
        with patch.object(self.buses.session, "post", side_effect=requests.ConnectTimeout("no route")) as post:
            with self.assertRaises(RuntimeError):  # so the scheduler does not log "executed successfully"
                jobs.prefetch_bus_schedules()
        self.assertLessEqual(post.call_count, 30)  # not 40 lines, 2 days, 3 tries: over a day in production
        row = self.log("bus_schedule_prefetch")
        self.assertEqual((row.status, row.records_processed), ("FAILED", 0))
        self.assertEqual((row.job_metadata["stored"], row.job_metadata["failed"]), (0, 2 * LINES))
        self.assertTrue(row.error_message)
        self.assertEqual(len(jobs.bus_cache_state["pending_lines"]), 2 * LINES)  # all of them are tried again
        with patch.object(self.buses.session, "post", side_effect=requests.ConnectTimeout("no route")) as post:
            jobs.retry_failed_bus_lines()
        self.assertLessEqual(post.call_count, 15)

    def bus_run(self, broken):
        def fetch(line_code):
            if line_code in broken:
                raise RuntimeError("no timetable")
            return [{"SGUNTIPI": d, "SYON": "G", "DT": "08:00"} for d in "ICP"]

        with patch.object(self.buses, "fetch_schedule_from_api", side_effect=fetch):
            jobs.prefetch_bus_schedules()
        return self.log("bus_schedule_prefetch")

    def test_a_few_lines_without_a_timetable_do_not_fail_the_bus_run(self):
        row = self.bus_run({"L01"})
        self.assertEqual((row.status, row.job_metadata["failed"]), ("SUCCESS", 2))

    def test_a_bus_run_that_lost_many_lines_fails_but_tries_them_all(self):
        with self.assertRaises(RuntimeError):
            self.bus_run({f"L{i:02}" for i in range(10)})
        row = self.log("bus_schedule_prefetch")
        self.assertEqual((row.status, row.job_metadata["stored"], row.job_metadata["failed"]), ("FAILED", 60, 20))

    def test_a_metro_run_without_any_timetable_fails_after_a_few_stations(self):
        with patch("src.api.services.metro_schedule_cache.metro_api_client.post", side_effect=requests.ConnectTimeout("no route")) as post:
            with self.assertRaises(RuntimeError):
                jobs.prefetch_metro_schedules()
        self.assertLessEqual(post.call_count, 15)
        row = self.log("metro_schedule_prefetch")
        self.assertEqual((row.status, row.job_metadata["failed"]), ("FAILED", LINES))

    def test_a_metro_run_without_stations_fails(self):
        with patch.object(self.metro, "get_station_direction_pairs", lambda: []), self.assertRaises(RuntimeError):
            jobs.prefetch_metro_schedules()
        self.assertEqual(self.log("metro_schedule_prefetch").status, "FAILED")

    def test_a_frozen_metro_run_is_not_called_a_success(self):
        with patch.object(self.metro, "freeze_cache", True):
            jobs.prefetch_metro_schedules()
        self.assertEqual(self.log("metro_schedule_prefetch").status, "SKIPPED")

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

    def test_health_names_the_jobs_without_a_good_run_since_yesterday(self):
        def ran(job_type, status, hours):
            with self.session() as db:
                db.add(JobExecution(job_type=job_type, status=status, start_time=datetime.now() - timedelta(hours=hours)))
                db.commit()

        for job in NIGHTLY:
            ran(job, "SKIPPED" if job.startswith("metro") else "SUCCESS", 20)
        self.assertEqual(self.client().get("/api/health/jobs").status_code, 200)
        with self.session() as db:
            db.query(JobExecution).filter(JobExecution.job_type.in_(NIGHTLY[:3])).delete()
            db.commit()
        ran(NIGHTLY[0], "RUNNING", 10)  # stuck
        ran(NIGHTLY[1], "SUCCESS", 40)  # stopped
        ran(NIGHTLY[2], "FAILED", 3)
        answer = self.client().get("/api/health/jobs")
        self.assertEqual((answer.status_code, answer.json()), (503, {"failing": sorted(NIGHTLY[:3])}))

    def test_nothing_is_left_that_reads_the_dead_trip_archive(self):
        self.assertEqual(self.client().get("/api/bus/500T/history").status_code, 404)
        self.assertNotIn("bus_line_days", Base.metadata.tables)
        self.assertNotIn("iett_archive_sync", jobs.job_stats)
