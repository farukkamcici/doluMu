"""What only a real Postgres can show: two processes that start at once (a deploy, or two of a `restart`).

Skipped without TEST_POSTGRES_URL, the address of an EMPTY database made for this: its tables are dropped.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api.istanbul import today_istanbul
    from src.api.models import Base, PlannedTrips
    from src.api.services import planned_trips
    from src.api.utils.init_db import create_tables

URL = os.getenv("TEST_POSTGRES_URL")
TOGETHER = 4
LINES = [f"L{n}" for n in range(300)]


@skipUnless(URL, "needs TEST_POSTGRES_URL")
class StartingAtOnceTests(TestCase):
    def setUp(self):
        self.engine = create_engine(URL, pool_size=TOGETHER)
        self.addCleanup(self.engine.dispose)
        self.assertEqual(set(inspect(self.engine).get_table_names()) - Base.metadata.tables.keys(), set(), "not a test database")
        self.addCleanup(Base.metadata.drop_all, self.engine)

    def together(self, work):
        barrier = Barrier(TOGETHER)

        def run(number):
            barrier.wait()
            work(number)

        with ThreadPoolExecutor(TOGETHER) as pool:
            list(pool.map(run, range(TOGETHER)))  # raises what one of them raised

    def test_the_tables_are_made_once(self):
        for _ in range(5):
            Base.metadata.drop_all(self.engine)
            self.together(lambda _: create_tables(self.engine))
        self.assertLessEqual(Base.metadata.tables.keys(), set(inspect(self.engine).get_table_names()))

    def test_the_hourly_write_of_two_processes_ends_well(self):
        create_tables(self.engine)
        session = sessionmaker(bind=self.engine)

        def app_api(path):
            # The app API need not list the lines in one order.
            lines = LINES if len(asked) % 2 else LINES[::-1]
            asked.append(path)
            return {"date": path[-10:], "lines": {line: [len(asked)] * 24 for line in lines}}

        asked = []
        with patch.object(planned_trips, "SessionLocal", session), patch.object(planned_trips, "_app_api", app_api):
            for _ in range(5):
                self.together(lambda _: planned_trips.refresh_planned_trips())
        with session() as db:
            rows = db.query(PlannedTrips).filter(PlannedTrips.date == today_istanbul()).all()
        self.assertEqual({row.line_name for row in rows}, set(LINES))
        self.assertTrue(all(len(row.trips) == 24 for row in rows))
