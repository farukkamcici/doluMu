"""What only a real Postgres can show: two processes that start at once (a deploy, or two of a `restart`).

Skipped without TEST_POSTGRES_URL, a Postgres on this machine. No test can harm what a database holds, whichever it is given:
- it connects to 127.0.0.1 and nowhere else;
- it works in a schema of its own with a random name. `CREATE SCHEMA` fails if the name exists, so what is in it was made here;
- the only thing ever dropped is that schema, by its name. No `drop_all`: it would drop by table names, which real data has too.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api.istanbul import today_istanbul
    from src.api.models import Base, PlannedTrips
    from src.api.services import planned_trips
    from src.api.utils.init_db import create_tables

URL = os.getenv("TEST_POSTGRES_URL")
TOGETHER = 4
LINES = [f"L{n}" for n in range(300)]


def local_engine(url, **options):
    """`hostaddr` is where libpq connects, over any host in the URL or the environment."""
    url = make_url(url)
    if url.get_backend_name() != "postgresql" or url.host not in ("localhost", "127.0.0.1") or url.query:
        raise ValueError("TEST_POSTGRES_URL must be a plain address on this machine")
    return create_engine(url, pool_size=TOGETHER, connect_args={"hostaddr": "127.0.0.1", **options})


def own_schema(test):
    """An engine that sees nothing but a new, empty schema, which is dropped after the test."""
    name = f"dolumu_test_{uuid4().hex}"
    admin = local_engine(URL)
    test.addCleanup(admin.dispose)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{name}"'))

    def drop():
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))

    test.addCleanup(drop)
    engine = local_engine(URL, options=f"-csearch_path={name}")
    test.addCleanup(engine.dispose)
    with engine.connect() as connection:  # a pooler in between may ignore the option
        test.assertEqual(connection.execute(text("SELECT current_schemas(false)")).scalar(), [name])
    test.assertEqual(inspect(engine).get_table_names(), [])
    return engine


class OnlyThisMachineTests(TestCase):
    def test_another_address_is_refused_before_anything_connects(self):
        for url in ("postgresql://u:p@db.example.com/dolumu", "postgresql://u:p@10.0.0.5/dolumu", "postgresql:///dolumu", "sqlite://",
                    "postgresql://u:p@localhost/dolumu?host=db.example.com", "postgresql://u:p@localhost/dolumu?hostaddr=10.0.0.5"):
            with self.assertRaises(ValueError, msg=url):
                local_engine(url)


@skipUnless(URL, "needs TEST_POSTGRES_URL")
class StartingAtOnceTests(TestCase):
    def together(self, work):
        barrier = Barrier(TOGETHER)

        def run(number):
            barrier.wait()
            work(number)

        with ThreadPoolExecutor(TOGETHER) as pool:
            list(pool.map(run, range(TOGETHER)))  # raises what one of them raised

    def test_the_tables_are_made_once(self):
        for _ in range(5):
            engine = own_schema(self)
            self.together(lambda _: create_tables(engine))
            self.assertEqual(Base.metadata.tables.keys(), set(inspect(engine).get_table_names()))

    def test_the_hourly_write_of_two_processes_ends_well(self):
        engine = own_schema(self)
        create_tables(engine)
        session = sessionmaker(bind=engine)

        def app_api(path):
            # The app API need not list the lines in one order, and each answer leaves out another one.
            lines = LINES if len(asked) % 2 else LINES[::-1]
            left_out = LINES[len(asked) % len(LINES)]
            asked.append(path)
            return {"date": path[-10:], "lines": {line: [len(asked)] * 24 for line in lines if line != left_out}}

        asked = []
        with patch.object(planned_trips, "SessionLocal", session), patch.object(planned_trips, "_app_api", app_api):
            for _ in range(5):
                self.together(lambda _: planned_trips.refresh_planned_trips())
        with session() as db:
            rows = db.query(PlannedTrips).filter(PlannedTrips.date == today_istanbul()).all()
        self.assertEqual({row.line_name for row in rows}, set(LINES))
        self.assertTrue(all(len(row.trips) == 24 for row in rows))
