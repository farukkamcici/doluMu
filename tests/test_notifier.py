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
        self.lines, self.broken = [], []
        self.up, self.age = True, timedelta(minutes=1)
        self.station_up, self.station_age = True, timedelta(minutes=1)
        self.sent = []
        notifier._last_run_saved = False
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
                "fetchedAt": self.before(self.age),
            }
        if not self.station_up:
            raise requests.HTTPError("502")
        return {"name": "Taksim", "outages": [{"kind": kind} for kind in self.broken], "fetchedAt": self.before(self.station_age)}

    def before(self, age):
        return None if age is None else (self.now - age).isoformat(timespec="milliseconds").replace("+00:00", "Z")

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
        self.assertEqual(self.run_for(4), [])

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

    def test_the_first_answer_after_a_missed_check_is_only_stored(self):
        for missed in (2, 40, 3 * 24 * 60):
            self.lines, self.broken = [], []
            self.run_for(4)
            self.up = False
            self.assertEqual(self.run_for(missed), [])
            self.up, self.lines, self.broken = True, ["M1", "M7"], ["lift"]
            self.assertEqual(self.run_for(30), [], missed)
            self.assertEqual(self.saved("outages"), {"taksim": ["lift"]})

    def test_the_first_newer_data_after_a_gap_is_the_silent_baseline(self):
        """A copy of the data seen before the gap is no baseline: what it lacks is old news."""
        for changed in ("lines", "broken"):
            self.lines, self.broken = [], []
            self.age = self.station_age = timedelta(minutes=1)
            self.run_for(6)
            self.up = False
            self.assertEqual(self.run_for(2), [])
            self.up = True
            for minutes in (5, 7):  # the copy seen before the missed check
                self.age = self.station_age = timedelta(minutes=minutes)
                self.assertEqual(self.run_for(2), [])
            self.age = self.station_age = timedelta(minutes=1)
            setattr(self, changed, ["M7"] if changed == "lines" else ["lift"])  # it began in the gap
            self.assertEqual(self.run_for(6), [], changed)
            self.lines, self.broken = self.lines + ["M2"], self.broken + ["escalator"]
            self.assertEqual(self.run_for(2), ["M2 hattında aksama", "Taksim: yürüyen merdiven arızalı"])
            self.now += timedelta(hours=2)  # past the hourly limit

    def test_newer_data_is_the_baseline_even_if_it_was_fetched_during_the_gap(self):
        self.settle()
        self.up = False
        self.run_for(2)
        self.up, self.age, self.station_age = True, timedelta(minutes=3), timedelta(minutes=3)
        self.lines, self.broken = ["M1"], ["lift"]
        self.assertEqual(self.run_for(2), [])
        self.age = self.station_age = timedelta(minutes=1)
        self.lines, self.broken = ["M1", "M7"], ["escalator", "lift"]
        self.assertEqual(self.run_for(2), ["M7 hattında aksama", "Taksim: yürüyen merdiven arızalı"])

    def test_every_third_check_missed(self):
        self.settle()
        for cycle in range(5):
            self.up = False
            self.assertEqual(self.run_for(2), [])
            self.up, self.lines, self.broken = True, ["M1"], ["lift"]  # began in the gap
            self.assertEqual(self.run_for(2), [], cycle)
            self.lines, self.broken = ["M1", "M7"], ["escalator", "lift"]
            self.assertEqual(self.run_for(2), ["M7 hattında aksama", "Taksim: yürüyen merdiven arızalı"], cycle)
            self.lines, self.broken = [], []
            self.now += timedelta(hours=2)  # past the hourly limit
            self.run_for(4)

    def test_every_third_check_of_a_station_missed(self):
        self.settle()
        for cycle in range(5):
            self.station_up = False
            self.assertEqual(self.run_for(2), [])
            self.station_up, self.broken = True, ["lift"]
            self.assertEqual(self.run_for(2), [], cycle)
            self.broken = ["escalator", "lift"]
            self.assertEqual(self.run_for(2), ["Taksim: yürüyen merdiven arızalı"], cycle)
            self.broken = []
            self.now += timedelta(hours=2)
            self.run_for(4)

    def test_a_restart_or_a_crashed_check_is_a_gap(self):
        self.settle()
        notifier._last_run_saved = False  # as in a new process
        self.lines, self.broken = ["M1"], ["lift"]
        self.assertEqual(self.run_for(4), [])
        with patch.object(notifier, "_save_state", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.run_for(2)
        self.lines = ["M1", "M2"]
        self.assertEqual(self.run_for(4), [])
        self.lines = ["M1", "M2", "M7"]
        self.assertEqual(self.run_for(2), ["M7 hattında aksama"])

    def test_a_station_stays_silent_until_its_own_data_is_newer(self):
        self.settle()
        self.station_up = False
        self.run_for(2)
        self.station_up = True
        for minutes in (5, 7, 9):  # the same copy, checked again and again
            self.station_age = timedelta(minutes=minutes)
            self.assertEqual(self.run_for(2), [])
        self.station_age, self.broken = timedelta(minutes=1), ["lift"]
        self.assertEqual(self.run_for(6), [])
        self.broken = ["escalator", "lift"]
        self.assertEqual(self.run_for(2), ["Taksim: yürüyen merdiven arızalı"])

    def test_old_data_after_an_outage_is_a_baseline_and_what_follows_much_later_too(self):
        self.settle()
        self.up = False
        self.run_for(40)
        self.up, self.age, self.lines = True, timedelta(minutes=20), ["M1"]
        self.assertEqual(self.run_for(10), [])
        self.assertEqual(self.saved("disruptions"), {"M1": "x"})
        self.age, self.lines = timedelta(minutes=1), ["M1", "M2"]
        self.assertEqual(self.run_for(10), [])
        self.lines = ["M1"]
        self.assertEqual(self.run_for(2), ["M2 normale döndü"])

    def test_data_that_stopped_while_the_app_api_kept_answering(self):
        self.settle()
        for minutes in range(3, 27, 2):
            self.age = timedelta(minutes=minutes)
            self.assertEqual(self.run_for(2), [])
        self.age, self.lines = timedelta(minutes=1), ["M1"]
        self.assertEqual(self.run_for(10), [])

    def test_a_copy_older_than_the_last_answer_is_dropped(self):
        self.lines, self.broken = ["M7"], ["lift"]
        self.settle()
        self.age = self.station_age = timedelta(minutes=10)
        self.lines, self.broken = [], ["escalator", "lift"]
        self.assertEqual(self.run_for(2), [])
        self.assertEqual((self.saved("disruptions"), self.saved("outages")), ({"M7": "x"}, {"taksim": ["lift"]}))
        self.age, self.lines = timedelta(minutes=1), ["M7"]  # only the station still comes from an old copy
        self.assertEqual(self.run_for(2), [])
        self.assertEqual(self.saved("outages"), {"taksim": ["lift"]})

    def test_a_station_has_its_own_gap(self):
        self.settle()
        for name, away, back in (("station_up", False, True), ("station_age", None, timedelta(minutes=1))):
            self.lines, self.broken = [], []
            self.run_for(4)
            setattr(self, name, away)
            self.broken, self.lines = ["lift"], ["M2"]
            self.assertEqual(self.run_for(10), ["M2 hattında aksama"])  # disruptions go on
            self.assertEqual(self.saved("outages"), {"taksim": []})
            setattr(self, name, back)
            self.assertEqual(self.run_for(10), [])
            self.assertEqual(self.saved("outages"), {"taksim": ["lift"]})
            self.now += timedelta(hours=2)  # past the hourly limit

    def test_a_slow_list_without_a_missed_check_is_no_gap(self):
        self.settle()
        for minutes in (3, 5, 7, 9, 11):  # one fetch of the six-minute list failed
            self.station_age = timedelta(minutes=minutes)
            self.assertEqual(self.run_for(2), [])
        self.station_age, self.broken = timedelta(minutes=1), ["lift"]
        self.assertEqual(self.run_for(2), ["Taksim: asansör arızalı"])

    def test_old_disruptions_do_not_hold_up_the_stations(self):
        self.settle()
        self.age, self.lines, self.broken = timedelta(minutes=16), ["M2"], ["lift"]
        self.assertEqual(self.run_for(2), ["Taksim: asansör arızalı"])
        self.assertEqual(self.saved("disruptions"), {})

    def test_wrong_clocks(self):
        self.settle()
        self.now += timedelta(days=30)  # the clock jumps ahead, then is set right
        self.run_for(4)
        self.now = START + timedelta(hours=1)
        self.lines = ["M1"]
        self.assertEqual(self.run_for(20), [])
        self.lines = ["M1", "M2"]
        self.assertEqual(self.run_for(2), ["M2 hattında aksama"])
        self.age, self.lines = -timedelta(minutes=1), []  # data from the future
        self.assertEqual(self.run_for(2), [])
        self.assertEqual(set(self.saved("disruptions")), {"M1", "M2"})

    def test_an_answer_without_a_usable_time(self):
        for value in (None, "", "soon", 5, "2026-12-22T11:00:00"):
            self.assertIsNone(notifier._time(value))
