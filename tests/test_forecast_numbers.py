"""The forecasts are a published result: they must not change because the timetables left the engine.

The expected numbers, and the hash over every column of every row, were made by the code before that (commit e05d036).
"""

import hashlib
import json
import logging
import os
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Importing the database models constructs an engine. No DB is contacted.
with patch.dict(os.environ, {"POSTGRES_PORT": "5432"}):
    from src.api.models import Base, MetroScheduleCache, TransportLine
    from src.api.services import batch_forecast
    from src.api.services.metro_service import metro_service

DAY = date(2026, 12, 23)
LINES = {"500T": 1, "15F": 1, "KADIKÖY - BEŞİKTAŞ": 3, "M4": 2, "M1": 2, "M7": 2, "MARMARAY": 2}


class Store:
    get_fallback_stats = staticmethod(dict)

    @staticmethod
    def get_calendar_features(_):
        return {"day_of_week": 2, "is_weekend": 0, "month": 12, "season": "Winter", "is_school_term": 1, "is_holiday": 0, "holiday_win_m1": 0, "holiday_win_p1": 0}

    @staticmethod
    def get_batch_historical_lags(*_):
        return {"seasonal": {}, "fallback": {}}

    @staticmethod
    def get_crowd_level(_, prediction, max_capacity):
        return "High" if prediction > max_capacity / 2 else "Low"


class ForecastNumbers(TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)
        with self.session() as db:
            db.add_all(TransportLine(line_name=name, transport_type_id=kind) for name, kind in LINES.items())
            for line, step in (("M4", 10), ("M1A", 20), ("M1B", 30)):
                stations = sorted(metro_service.get_line(line)["stations"], key=lambda s: s["order"])
                for station in (stations[0], stations[1], stations[-1]):  # the second one must not count
                    for direction in station["directions"]:
                        # The last night İBB answered, and an older one that must not count.
                        for day, first in ((date(2026, 10, 22), 6), (date(2026, 10, 21), 1)):
                            times = [f"{h:02}:{m:02}" for h in range(first, 24) for m in range(0, 60, step)] + ["00:10"]
                            db.add(MetroScheduleCache(station_id=station["id"], direction_id=direction["id"], valid_for=day,
                                                      payload={"Data": [{"TimeInfos": {"Times": times}}]}, source_status="SUCCESS"))
            db.commit()

    def forecast(self):
        rows = []

        class Insert:
            values = staticmethod(lambda made: rows.extend(made) or Insert)
            excluded = SimpleNamespace(**dict.fromkeys(("predicted_value", "occupancy_pct", "crowd_level", "max_capacity", "trips_per_hour", "vehicle_capacity")))
            on_conflict_do_update = staticmethod(lambda **_: text("SELECT 1"))

        weather = {h: {"temperature_2m": 9.0, "precipitation": 0.0, "wind_speed_10m": 5.0} for h in range(24)}
        model = SimpleNamespace(predict=lambda df: [100.0 + 7 * i % 900 for i in range(len(df))])
        capacity = SimpleNamespace(get_capacity_meta=lambda name: SimpleNamespace(expected_capacity_weighted_int=1000 if name[0] == "M" else 90))
        with patch.object(batch_forecast, "SessionLocal", self.session), patch.object(batch_forecast, "insert", lambda _: Insert), \
                patch.object(batch_forecast, "fetch_daily_weather_data_sync", return_value=weather), \
                patch.object(batch_forecast.iett_registry, "active_codes", return_value=None):
            result = batch_forecast.run_daily_forecast_job(None, Store, model, DAY, 1, capacity_store=capacity)
        return result, {(row["line_name"], row["hour"]): row for row in rows}

    def test_every_line_counts_the_trips_it_counted_before(self):
        result, rows = self.forecast()
        self.assertEqual(len(rows), 24 * len(LINES), result)
        trips = {line: [rows[line, hour]["trips_per_hour"] for hour in range(24)] for line in LINES}
        one = [1] * 24
        self.assertEqual(trips, {
            "500T": one, "15F": one, "KADIKÖY - BEŞİKTAŞ": one, "M7": one,  # without a timetable
            "M4": [2] + [0] * 5 + [12] * 18,
            "M1": [4] + [0] * 5 + [10] * 18,
            "MARMARAY": [0, 0, 0, 0, 0, 1, 22, 22, 24, 22, 24, 22, 24, 22, 24, 22, 24, 22, 24, 22, 21, 15, 8, 0],
        })
        made = json.dumps(sorted([line, hour, {k: str(v) for k, v in row.items()}] for (line, hour), row in rows.items()), ensure_ascii=False)
        self.assertEqual(hashlib.sha256(made.encode()).hexdigest(), "d6dd3cb3d71c08febf2149e16cb85536c693d8532c5207dfb38b9176796a949d")
