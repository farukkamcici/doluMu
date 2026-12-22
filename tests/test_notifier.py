"""Offline checks of the disruption notifier: what is new is announced, what changed during a data gap is not."""

import logging
import os
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec, module_from_spec
from unittest import TestCase
from unittest.mock import patch

import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Importing the database models constructs an engine. No DB is contacted.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    import src.api.db  # noqa: F401 - for start_engine
    from src.api.models import Base, Device, NotificationLog, NotifyState, Subscription

M1, LIFT, ESCALATOR = "M1 hattında aksama", "Taksim: asansör arızalı", "Taksim: yürüyen merdiven arızalı"


class NotifierTests(TestCase):
    """The feed renews the disruptions every 2 minutes and the outage lists every 6; the engine checks every 2."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            db.add(Device(id="d", push_token="t", platform="ios", locale="tr"))
            for line in ("M1", "M2"):
                db.add(Subscription(device_id="d", kind="line_disruption", target=line))
            db.add(Subscription(device_id="d", kind="station_outage", target="taksim"))
            db.commit()
        self.now = datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc)
        self.minute = 0
        self.lines, self.broken = [], []  # in the real world; the app API has them from the last fetch
        self.fetch()
        self.feed_up = self.app_api_up = self.station_up = self.engine_up = True
        self.sent = []
        self.start_engine()

    def start_engine(self):
        """A new process: only the database is kept."""
        spec = find_spec("src.api.services.notifier")
        self.notifier = module_from_spec(spec)
        spec.loader.exec_module(self.notifier)
        self.notifier.SessionLocal = self.session
        self.notifier._now = lambda: self.now
        self.notifier._app_api = self.app_api
        self.notifier.send = lambda db, messages: self.sent.extend(title for _, title, _, _ in messages)

    def app_api(self, path):
        if not self.app_api_up or (path != "/status" and not self.station_up):
            raise requests.HTTPError("502")
        return self.status if path == "/status" else self.station

    def fetch(self):
        at = self.now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        if self.minute % 2 == 0:
            self.status = {"disruptions": [{"line": line, "message": "x"} for line in self.lines], "fetchedAt": at}
        if self.minute % 6 == 0:
            self.station = {"name": "Taksim", "outages": [{"kind": kind} for kind in self.broken], "fetchedAt": at}

    def run_for(self, minutes, missed=lambda check: False):
        """What is sent in this time, sorted. The hourly limit is lifted: it would hide a repeat."""
        self.sent = []
        for _ in range(minutes // 2):
            self.now += timedelta(minutes=2)
            self.minute += 2
            if self.feed_up:
                self.fetch()
            with self.session() as db:
                db.query(NotificationLog).delete()
                db.commit()
            if self.engine_up and not missed(self.minute // 2):
                self.notifier.check_status()
        return sorted(self.sent)

    def saved(self):
        with self.session() as db:
            return {row.key: row.value for row in db.query(NotifyState)}

    def test_changes_are_announced_once(self):
        self.assertEqual(self.run_for(12), [])
        self.lines, self.broken = ["M1"], ["lift"]
        self.assertEqual(self.run_for(60), [M1, LIFT])
        self.lines, self.broken = [], []
        self.assertEqual(self.run_for(60), ["M1 normale döndü"])

    def test_every_second_or_third_check_missed(self):
        for every in (2, 3):
            for offset in range(every):
                with self.subTest(every=every, offset=offset):
                    missed = lambda check: check % every == offset
                    self.lines, self.broken = [], []
                    self.run_for(24)
                    for _ in range(5):
                        self.lines, self.broken = ["M1"], ["lift"]
                        self.assertEqual(self.run_for(12, missed), [M1, LIFT])
                        self.lines, self.broken = [], []
                        self.assertEqual(self.run_for(12, missed), ["M1 normale döndü"])

    def test_every_second_or_third_answer_failed(self):
        for name in ("app_api_up", "station_up"):
            for every in (2, 3):
                for offset in range(every):
                    with self.subTest(name=name, every=every, offset=offset):
                        def failed(check):
                            setattr(self, name, check % every != offset)
                            return False

                        self.lines, self.broken = [], []
                        self.run_for(24)
                        self.lines, self.broken = ["M1"], ["lift"]
                        self.assertEqual(self.run_for(12, failed), [M1, LIFT])
                        setattr(self, name, True)

    def test_nothing_old_after_an_outage_of_hours(self):
        for name in ("feed_up", "app_api_up", "engine_up"):
            with self.subTest(name):
                self.lines, self.broken = ["M2"], []
                self.run_for(60)
                setattr(self, name, False)
                self.lines, self.broken = ["M1"], ["lift"]
                self.assertEqual(self.run_for(300), [])
                setattr(self, name, True)
                self.assertEqual(self.run_for(6), [])  # both have new data now
                self.lines, self.broken = ["M1", "M2"], ["escalator", "lift"]
                self.assertEqual(self.run_for(6), ["M2 hattında aksama", ESCALATOR])

    def test_a_restart_loses_nothing(self):
        self.run_for(12)
        self.engine_up = False
        self.lines, self.broken = ["M1"], ["lift"]
        self.run_for(6)
        self.start_engine()
        self.engine_up = True
        self.assertEqual(self.run_for(30), [M1, LIFT])
        self.start_engine()
        self.assertEqual(self.run_for(30), [])

    def test_the_same_or_older_data_changes_nothing(self):
        self.lines, self.broken = ["M1"], ["lift"]
        self.run_for(12)
        self.feed_up, before = False, self.saved()
        self.assertEqual(self.run_for(10), [])
        self.status = {"disruptions": [], "fetchedAt": "2026-12-22T11:01:00.000Z"}
        self.station = {"name": "Taksim", "outages": [], "fetchedAt": "2026-12-22T11:01:00.000Z"}
        self.assertEqual(self.run_for(2), [])
        self.assertEqual(self.saved(), before)

    def test_the_limits(self):
        for minutes, expected in ((14, [M1, LIFT]), (16, [LIFT]), (30, [LIFT]), (32, [])):
            with self.subTest(minutes):
                self.lines, self.broken = [], []
                self.minute = 0
                self.run_for(60)  # ends with new data for both
                self.feed_up = False
                self.run_for(minutes - 2)
                self.feed_up, self.minute = True, -2  # and so does the next check
                self.lines, self.broken = ["M1"], ["lift"]
                self.assertEqual(self.run_for(2), expected)

    def test_a_state_saved_before_there_were_data_times(self):
        with self.session() as db:
            db.add(NotifyState(key="disruptions", value={"M2": "from October"}))
            db.add(NotifyState(key="outages", value={"taksim": []}))
            db.commit()
        self.lines, self.broken = ["M1"], ["lift"]
        self.fetch()
        self.assertEqual(self.run_for(60), [])

    def test_a_station_without_outage_lists_keeps_its_state(self):
        self.broken = ["lift"]
        self.run_for(12)
        self.feed_up, self.station = False, {"name": "Taksim", "outages": [], "fetchedAt": None}
        self.assertEqual(self.run_for(4), [])
        self.feed_up, self.broken = True, ["escalator", "lift"]
        self.assertEqual(self.run_for(6), [ESCALATOR])

    def test_a_bad_answer_changes_nothing_and_stops_nothing_else(self):
        """Whatever is wrong with one answer, it is not used, and the others are still checked."""
        at = "2027-01-01T00:00:00.000Z"
        times = [{"fetchedAt": bad} for bad in (None, "", "x", 5, [], "2027-01-01T00:00:00", "2027-01-01")]
        rows = [None, {}, "x", 5, [None], ["x"], [{}], [{"line": "M1"}], [{"line": None, "message": "x"}],
                [{"line": [], "message": "x"}], [{"line": "M1", "message": None}], [{"kind": None}], [{"kind": []}]]
        for name in ("status", "station"):
            rows_key = "disruptions" if name == "status" else "outages"  # also the key of the saved state
            good = {"name": "Taksim", "disruptions": [], "outages": [], "fetchedAt": at}
            bad_answers = [None, [], "x", 5, {}, {k: v for k, v in good.items() if k != "fetchedAt"},
                           {k: v for k, v in good.items() if k != rows_key}]
            bad_answers += [{**good, **bad} for bad in times] + [{**good, rows_key: bad} for bad in rows]
            if name == "station":
                bad_answers += [{**good, "name": None}]
            for bad in bad_answers:
                with self.subTest(name=name, bad=bad):
                    self.start_engine()
                    self.lines, self.broken = ["M2"], ["escalator"]
                    self.minute = 0
                    self.run_for(12)
                    before = self.saved()
                    self.lines, self.broken = ["M1", "M2"], ["escalator", "lift"]
                    real = self.app_api
                    self.notifier._app_api = lambda path: bad if (path == "/status") == (name == "status") else real(path)
                    self.assertEqual(self.run_for(6), [LIFT] if name == "status" else [M1])
                    self.assertEqual(self.saved()[rows_key], before[rows_key])
                    self.start_engine()
                    self.assertEqual(self.run_for(6), [M1] if name == "status" else [LIFT])

    def test_stations_are_checked_when_the_status_fails(self):
        self.run_for(12)
        self.broken = ["lift"]

        def status_down(path):
            if path == "/status":
                raise requests.HTTPError("502")
            return self.app_api(path)

        self.notifier._app_api = status_down
        self.assertEqual(self.run_for(6), [LIFT])

    def test_a_broken_stored_time_is_no_last_data(self):
        for bad in (None, "", "x", 5, {}, "2026-12-22T11:00:00"):
            with self.subTest(bad=bad):
                self.lines, self.broken = [], []
                self.minute = 0
                self.run_for(10)
                with self.session() as db:
                    db.get(NotifyState, "data_times").value = {"status": bad, "station:taksim": bad}
                    db.commit()
                self.start_engine()
                self.lines, self.broken = ["M1"], ["lift"]
                self.assertEqual(self.run_for(2), [])  # both have new data now
                self.lines, self.broken = ["M1", "M2"], ["escalator", "lift"]
                self.assertEqual(self.run_for(6), ["M2 hattında aksama", ESCALATOR])

    def test_an_empty_list_is_a_real_answer(self):
        self.lines, self.broken = ["M1"], ["lift"]
        self.run_for(12)
        self.lines, self.broken = [], []
        self.assertEqual(self.run_for(6), ["M1 normale döndü"])
        self.assertEqual((self.saved()["disruptions"], self.saved()["outages"]), ({}, {"taksim": []}))
