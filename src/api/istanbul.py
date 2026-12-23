"""Today in Istanbul: the server runs on UTC, where it is still yesterday until 03:00."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

ISTANBUL = ZoneInfo("Europe/Istanbul")


def today_istanbul() -> date:
    return datetime.now(ISTANBUL).date()
