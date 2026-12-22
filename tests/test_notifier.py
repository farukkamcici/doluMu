"""Offline checks of the disruption notifier: no burst of old news when live data returns."""

import logging
import os
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Importing the database models constructs an engine. No DB is contacted.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api.models import Base, Device, NotificationLog, NotifyState, Subscription
    from src.api.services import notifier

START = datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc)
KNOWN = [{"kind": "lift", "working": 1, "broken": 1}]


class NotifierTests(TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            db.add(Device(id="d", push_token="t", platform="ios", locale="tr"))
            for line in ("M1", "M2", "M7"):
                db.add(Subscription(device_id="d", kind="line_disruption", target=line))
            db.add(Subscription(device_id="d", kind="station_outage", target="taksim"))
            db.commit()
        self.now = START
        self.lines, self.broken, self.equipment = [], [], KNOWN
        self.up, self.age = True, timedelta(minutes=1)
        self.sent = []
        for target, name, value in (
            (notifier, "SessionLocal", self.session), (notifier, "_now", lambda: self.now),
            (notifier, "_app_api", self.app_api), (notifier, "send", self.send),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def app_api(self, path):
        if not self.up:
            raise requests.HTTPError("502")
        if path == "/status":
            return {
                "disruptions": [{"line": line, "message": "x"} for line in self.lines],
                "equipment": self.equipment,
                "fetchedAt": (self.now - self.age).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            }
        return {"name": "Taksim", "outages": [{"kind": kind} for kind in self.broken]}

    def send(self, db, messages):
        self.sent += [title for _, title, _, _ in messages]
        return len(messages)

    def run_for(self, minutes):
        """What the two-minute job sends in this time."""
        self.sent = []
        for _ in range(minutes // 2):
            self.now += timedelta(minutes=2)
            notifier.check_status()
        return self.sent

    def save(self, key, value):
        with self.session() as db:
            db.merge(NotifyState(key=key, value=value))
            db.commit()

    def saved(self, key):
        with self.session() as db:
            return db.get(NotifyState, key).value

    def settle(self):
        self.assertEqual(self.run_for(20), [])

    def test_changes_are_announced_once(self):
        self.settle()
        self.lines, self.broken = ["M2"], ["lift"]
        self.assertEqual(self.run_for(2), ["M2 hattında aksama", "Taksim: asansör arızalı"])
        with self.session() as db:  # without the hourly limit, which would hide a repeat
            db.query(NotificationLog).delete()
            db.commit()
        self.assertEqual(self.run_for(30), [])
        self.lines = []
        self.assertEqual(self.run_for(10), ["M2 normale döndü"])

    def test_no_burst_from_a_state_saved_before_this_guard(self):
        self.save("disruptions", {"M1": "from October"})
        self.save("outages", {"taksim": []})
        self.lines, self.broken = ["M2", "M7"], ["lift"]
        self.assertEqual(self.run_for(60), [])
        self.lines = ["M2"]
        self.assertEqual(self.run_for(2), ["M7 normale döndü"])

    def test_no_burst_after_days_without_data(self):
        self.settle()
        self.up = False
        self.assertEqual(self.run_for(3 * 24 * 60), [])
        self.up, self.lines, self.broken = True, ["M1", "M2", "M7"], ["lift", "escalator"]
        self.assertEqual(self.run_for(60), [])
        self.assertEqual(self.saved("outages"), {"taksim": ["escalator", "lift"]})
        self.lines = ["M1", "M2"]
        self.assertEqual(self.run_for(2), ["M7 normale döndü"])

    def test_quiet_time_ends_after_fifteen_minutes(self):
        self.settle()
        self.now += timedelta(hours=5)
        self.run_for(2)
        self.lines = ["M1"]
        self.assertEqual(self.run_for(12), [])
        self.now += timedelta(minutes=1)
        self.lines = ["M1", "M2"]
        self.assertEqual(self.run_for(2), ["M2 hattında aksama"])

    def test_data_that_aged_out_counts_as_a_gap_although_the_job_missed_little(self):
        self.settle()
        for minutes in range(2, 30, 2):  # no new data: the app API serves the same, ageing answer
            self.age = timedelta(minutes=minutes)
            self.assertEqual(self.run_for(2), [])
        self.up = False
        self.run_for(4)
        self.up, self.age, self.lines = True, timedelta(0), ["M1"]
        self.assertEqual(self.run_for(40), [])

    def test_a_short_failure_loses_nothing(self):
        self.settle()
        self.up = False
        self.run_for(10)
        self.up, self.lines = True, ["M2"]
        self.assertEqual(self.run_for(2), ["M2 hattında aksama"])

    def test_missing_outage_lists_are_not_repairs(self):
        self.broken = ["lift"]
        self.settle()
        self.equipment, self.broken = [], []
        self.lines = ["M2"]
        self.assertEqual(self.run_for(10), ["M2 hattında aksama"])  # disruptions go on
        self.assertEqual(self.saved("outages"), {"taksim": ["lift"]})
        self.equipment, self.broken = KNOWN, ["escalator", "lift"]
        self.assertEqual(self.run_for(30), [])
        self.broken = ["escalator", "lift", "walkway"]
        self.assertEqual(self.run_for(2), ["Taksim: yürüyen bant arızalı"])

    def test_wrong_clocks(self):
        self.settle()
        self.now += timedelta(days=30)  # the server's clock jumps ahead, then is set right
        self.run_for(4)
        self.now = START + timedelta(hours=1)
        self.lines = ["M1"]
        self.assertEqual(self.run_for(20), [])
        self.lines = ["M1", "M2"]
        self.assertEqual(self.run_for(2), ["M2 hattında aksama"])

    def test_an_answer_without_a_usable_time(self):
        for value in (None, "", "soon", 5, "2026-12-22T11:00:00"):
            self.assertIsNone(notifier._time(value))
