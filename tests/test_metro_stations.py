"""Offline: stations and timetables come from what is stored, without asking Metro İstanbul."""

import os
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

# The router imports the database and sign-in modules, which need these to load; nothing connects or signs.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432", "JWT_SECRET_KEY": "test"}):
    from src.api.clients.metro_api import metro_api_client
    from src.api.db import get_db
    from src.api.routers import metro


class MetroStationsTests(TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(metro.router)
        app.dependency_overrides[get_db] = lambda: None
        self.client = TestClient(app)
        offline = patch.object(metro_api_client.session, "request", side_effect=AssertionError("asked Metro İstanbul"))
        offline.start()
        self.addCleanup(offline.stop)

    def stations(self, code):
        return self.client.get(f"/metro/lines/{code}/stations")

    def test_every_line_answers_exactly_the_stored_stations(self):
        topology = metro.metro_service.get_topology()
        self.assertIn("M2", topology["lines"])
        for code, line in topology["lines"].items():
            with self.subTest(code):
                answer = self.stations(code)
                self.assertEqual(answer.status_code, 200)
                body = answer.json()
                self.assertEqual((body["line_code"], body["line_id"]), (code, line["id"]))
                self.assertEqual(body["updated_at"], topology["metadata"]["generated_at"])
                stored = sorted(line["stations"], key=lambda s: s["order"])
                self.assertEqual(len(body["stations"]), len(stored))
                for got, kept in zip(body["stations"], stored):
                    for key in ("id", "name", "description", "order", "coordinates", "directions"):
                        self.assertEqual(got[key], kept[key])
                    has = kept["accessibility"]
                    self.assertEqual(got["accessibility"], {
                        "has_elevator": has["elevator"], "has_escalator": has["escalator"],
                        "elevator_count": None if has["elevator"] else 0,
                        "escalator_count": None if has["escalator"] else 0,
                        "has_baby_room": has["babyRoom"], "has_wc": has["wc"], "has_masjid": has["masjid"],
                    })

    def test_missing_data_is_said_not_invented(self):
        self.assertEqual(self.stations("M99").status_code, 404)
        station = {**metro.metro_service.get_stations("M2")[0], "coordinates": None}
        with patch.object(metro.metro_service, "get_stations", return_value=[station]):
            self.assertIsNone(self.stations("M2").json()["stations"][0]["coordinates"])
        with patch.object(metro.metro_service, "get_stations", return_value=[]):
            self.assertEqual(self.stations("M2").status_code, 503)

    def ask(self, what, station=24, direction=None):
        direction = direction or metro.metro_service.get_station_directions("M2", 24)[0]["id"]
        return self.client.post(f"/metro/{what}", json={"BoardingStationId": station, "DirectionId": direction})

    def test_timetable_is_the_stored_one_with_its_day_or_nothing(self):
        stored = {"Success": True, "Data": [{"TimeInfos": {"Times": ["06:00"]}}]}
        cache = patch.object(metro.metro_schedule_cache_service, "get_cached_schedule")
        with cache as get:
            get.return_value = (stored, True, SimpleNamespace(valid_for=date(2026, 10, 21)))
            self.assertEqual(self.ask("schedule").json(), {**stored, "ValidFor": "2026-10-21"})
            get.return_value = (None, True, None)
            self.assertEqual(self.ask("schedule").status_code, 503)
            self.assertEqual(self.ask("schedule", station=999999).status_code, 404)

    def test_travel_times_are_said_to_be_missing_at_once(self):
        self.assertEqual(self.ask("duration").status_code, 503)
