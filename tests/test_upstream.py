"""Offline checks for alert recovery and service hours."""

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
    from src.api.services import status_service as status
    from src.api.services.iett_registry import IettLineRegistry


class TransitTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.registry = IettLineRegistry()
        stack.enter_context(patch.object(status, "iett_registry", self.registry))
        self.alerts = stack.enter_context(patch.object(status.status_service, "_fetch_alerts", return_value=[]))
        self.addCleanup(status._status_cache.clear)

    def refresh(self, error=None):
        with patch.object(self.registry, "_fetch", side_effect=error, return_value={"34"}):
            self.registry._refresh()

    def test_nobody_waits_right_after_a_start(self):
        release = Event()
        self.addCleanup(release.set)
        with patch.object(self.registry, "_fetch", side_effect=lambda: release.wait(5) and {"34"}):
            status.status_service.get_line_status("34")
        self.alerts.assert_not_called()

    def test_only_connection_timeouts_affect_other_services(self):
        for error in (ValueError(), requests.ReadTimeout(), requests.HTTPError()):
            self.refresh(error)
            self.assertFalse(self.registry.connection_unavailable())

    def test_a_cached_alert_wins(self):
        self.refresh(requests.ConnectTimeout())
        today = datetime.now(status.status_service.tz).date()
        alert = [{"text": "test", "time": "", "type": ""}]
        status._status_cache[f"alerts:34:{today}"] = alert
        self.assertEqual(status.status_service.get_line_status("34")["alerts"], alert)

    def test_a_skipped_question_is_asked_after_recovery(self):
        self.refresh(requests.ConnectTimeout())
        self.assertEqual(status.status_service.get_line_status("34")["status"], "ACTIVE")
        self.alerts.assert_not_called()
        self.refresh()
        status.status_service.get_line_status("34")
        self.alerts.assert_called_once()

    def test_a_bus_is_shown_at_every_hour_and_a_metro_line_at_its_own(self):
        self.assertIsNone(forecast._get_service_hours("34"))
        self.assertTrue(forecast._is_hour_in_service(3, None))
        hours = forecast._get_service_hours("M4")
        self.assertEqual((hours["first_hour"], forecast._is_hour_in_service(3, hours)), (6, False))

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
                status.status_service.get_line_status("34")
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
