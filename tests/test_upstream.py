"""Offline checks for timetable and alert recovery."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from threading import Event, current_thread
from unittest import TestCase
from unittest.mock import patch

import requests

# Importing the database models constructs an engine. No DB is contacted.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api.routers import forecast
    from src.api.services import schedule_service as schedules
    from src.api.services import status_service as status
    from src.api.services.iett_registry import IettLineRegistry


class TransitTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.registry = IettLineRegistry()
        stack.enter_context(patch.object(schedules, "iett_registry", self.registry))
        stack.enter_context(patch.object(status, "iett_registry", self.registry))
        stack.enter_context(patch.object(schedules, "SessionLocal"))
        self.db = stack.enter_context(patch.object(schedules, "bus_schedule_cache_service", wraps=schedules.bus_schedule_cache_service))
        self.db.get_cached_schedule.return_value = (None, False, None)
        self.db.fetch_schedule_from_api.return_value = []
        self.db.store_schedule.return_value = None
        self.alerts = stack.enter_context(patch.object(status.status_service, "_fetch_alerts", return_value=[]))
        self.addCleanup(schedules._schedule_cache.clear)
        self.addCleanup(status._status_cache.clear)

    def refresh(self, error=None):
        with patch.object(self.registry, "_fetch", side_effect=error, return_value={"34"}):
            self.registry._refresh()

    def test_nobody_waits_right_after_a_start(self):
        release = Event()
        self.addCleanup(release.set)
        with patch.object(self.registry, "_fetch", side_effect=lambda: release.wait(5) and {"34"}):
            self.assertEqual(schedules.schedule_service.get_schedule("34")["data_status"], "FETCH_FAILED")
            status.status_service.get_line_status("34")
        self.db.fetch_schedule_from_api.assert_not_called()
        self.alerts.assert_not_called()

    def test_only_connection_timeouts_affect_other_services(self):
        for error in (ValueError(), requests.ReadTimeout(), requests.HTTPError()):
            self.refresh(error)
            self.assertFalse(self.registry.connection_unavailable())

    def test_cached_schedule_and_alert_win(self):
        self.refresh(requests.ConnectTimeout())
        payload = {"G": ["10:00"], "D": []}
        self.db.get_cached_schedule.return_value = (payload, False, None)
        self.assertEqual(schedules.schedule_service.get_schedule("34"), payload)
        today = datetime.now(status.status_service.tz).date()
        alert = [{"text": "test", "time": "", "type": ""}]
        status._status_cache[f"alerts:34:{today}"] = alert
        self.assertEqual(status.status_service.get_line_status("34")["alerts"], alert)
        self.db.fetch_schedule_from_api.assert_not_called()

    def test_skip_is_not_persisted_and_recovery_works(self):
        self.refresh(requests.ConnectTimeout())
        self.assertIsNone(forecast._get_service_hours("34"))
        self.assertEqual(schedules.schedule_service.get_schedule("34")["data_status"], "FETCH_FAILED")
        self.assertEqual(status.status_service.get_line_status("34")["status"], "ACTIVE")
        self.db.fetch_schedule_from_api.assert_not_called()
        self.db.store_schedule.assert_not_called()
        self.alerts.assert_not_called()
        self.refresh()
        self.db.build_filtered_payload.return_value = {"G": ["10:00", "11:00"], "D": []}
        hours = forecast._get_service_hours("34")
        assert hours is not None
        self.assertEqual(hours["first_hour"], 10)
        status.status_service.get_line_status("34")
        self.alerts.assert_called_once()
        self.db.store_schedule.assert_called_once()

    def test_late_refresh_holds_back_misses_until_one_probe_recovers(self):
        self.refresh(requests.ConnectTimeout())
        self.registry._failed_at -= 631
        started, release = Event(), Event()
        workers = []

        def fetch():
            workers.append(current_thread())
            started.set()
            if not release.wait(5):
                raise AssertionError("refresh not released")
            return {"34"}

        with patch.object(self.registry, "_fetch", side_effect=fetch) as probe:
            self.assertTrue(self.registry.connection_unavailable())
            self.assertTrue(started.wait(2))
            try:
                with ThreadPoolExecutor(max_workers=10) as pool:
                    blocked = list(pool.map(lambda _: self.registry.connection_unavailable(), range(100)))
                self.assertEqual(sum(blocked), 100)
                self.assertIsNone(forecast._get_service_hours("34"))
                status.status_service.get_line_status("34")
                self.db.fetch_schedule_from_api.assert_not_called()
                self.db.store_schedule.assert_not_called()
                self.alerts.assert_not_called()
            finally:
                release.set()
                workers[0].join(2)
            probe.assert_called_once()
            self.assertFalse(self.registry.connection_unavailable())
            self.assertEqual(self.registry.active_codes(), {"34"})

    @patch("src.api.services.iett_registry.time")
    def test_failure_signal_expires_even_if_refresh_stalls(self, clock):
        clock.time.return_value = 1000
        self.refresh(requests.ConnectTimeout())
        started, release = Event(), Event()
        workers = []

        def stall():
            workers.append(current_thread())
            started.set()
            release.wait(5)
            return {"34"}

        with patch.object(self.registry, "_fetch", side_effect=stall) as probe:
            try:
                for elapsed in (0, 29, 30, 86400):
                    clock.time.return_value = 1631 + elapsed
                    clock.monotonic.return_value = 631 + elapsed
                    self.assertEqual(self.registry.connection_unavailable(), elapsed < 30, elapsed)
                    self.assertTrue(started.wait(2))
                probe.assert_called_once()
            finally:
                release.set()
                if workers:
                    workers[0].join(2)
