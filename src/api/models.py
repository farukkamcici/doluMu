from sqlalchemy import Column, Integer, String, Date, Float, UniqueConstraint, DateTime, Text, JSON, Enum as SQLEnum
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.sql import func
import enum

Base = declarative_base()

class ReportType(enum.Enum):
    """Report type enumeration"""
    bug = "bug"
    data = "data"
    feature = "feature"

class TransportLine(Base):
    __tablename__ = "transport_lines"

    line_name = Column(String, primary_key=True, index=True)
    transport_type_id = Column(Integer)
    road_type = Column(String)
    line = Column(String)

class DailyForecast(Base):
    __tablename__ = "daily_forecasts"

    id = Column(Integer, primary_key=True, index=True)
    line_name = Column(String, index=True, nullable=False)
    date = Column(Date, nullable=False)
    hour = Column(Integer, nullable=False)
    predicted_value = Column(Float, nullable=False)
    occupancy_pct = Column(Integer, nullable=False)
    crowd_level = Column(String, nullable=False)
    max_capacity = Column(Integer, nullable=False)
    trips_per_hour = Column(Integer, nullable=True)
    vehicle_capacity = Column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint('line_name', 'date', 'hour', name='_line_date_hour_uc'),
    )

class PlannedTrips(Base):
    """Bus trips per hour from İETT's real timetables, for the occupancy people see (services/planned_trips.py)."""
    __tablename__ = "planned_trips"

    line_name = Column(String, primary_key=True)
    date = Column(Date, primary_key=True, index=True)
    trips = Column(JSON, nullable=False)  # 24 numbers, both directions together; null: unknown


class JobExecution(Base):
    """Tracks the execution history of batch jobs."""
    __tablename__ = "job_executions"

    id = Column(Integer, primary_key=True, index=True)
    job_type = Column(String, default="daily_forecast")
    target_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    status = Column(String)
    start_time = Column(DateTime(timezone=True), server_default=func.now())
    end_time = Column(DateTime(timezone=True), nullable=True)
    records_processed = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    job_metadata = Column(JSON, nullable=True)

class AdminUser(Base):
    """Admin users for accessing the admin panel."""
    __tablename__ = "admin_users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_login = Column(DateTime(timezone=True), nullable=True)

class UserReport(Base):
    """User reports for bug reports, data issues, and feature requests."""
    __tablename__ = "user_reports"

    id = Column(Integer, primary_key=True, index=True)
    report_type = Column(SQLEnum(ReportType), nullable=False, index=True)
    line_code = Column(String, nullable=True, index=True)
    description = Column(Text, nullable=False)
    contact_email = Column(String, nullable=True)
    status = Column(String, default="new", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MetroScheduleCache(Base):
    """Metro Istanbul timetables per station/direction, the last of October 2026. Only the forecasts read them (stored_trips.py)."""
    __tablename__ = "metro_schedules"

    id = Column(Integer, primary_key=True, index=True)
    station_id = Column(Integer, nullable=False, index=True)
    direction_id = Column(Integer, nullable=False, index=True)
    line_code = Column(String, nullable=True, index=True)
    station_name = Column(String, nullable=True)
    direction_name = Column(String, nullable=True)
    valid_for = Column(Date, nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    fetched_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    source_status = Column(String, nullable=False, default="SUCCESS")
    error_message = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint('station_id', 'direction_id', 'valid_for', name='uq_station_direction_valid_date'),
    )


class BusScheduleCache(Base):
    """İETT timetables per line, the last of October 2026. Only the rerun of an old forecast reads them (stored_trips.py)."""
    __tablename__ = "bus_schedules"

    id = Column(Integer, primary_key=True, index=True)
    line_code = Column(String, nullable=False, index=True)
    valid_for = Column(Date, nullable=False, index=True)
    day_type = Column(String(1), nullable=False, index=True)  # I/C/P
    payload = Column(JSON, nullable=False)
    fetched_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    source_status = Column(String, nullable=False, default="SUCCESS")
    error_message = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint('line_code', 'valid_for', 'day_type', name='uq_bus_line_valid_day_type'),
    )


class IettDailyJourneys(Base):
    """Journeys per day for İETT's 50 busiest lines (GetIettYolculukHat): 2023-04-27 to 2026-10-17, when the source stopped."""
    __tablename__ = "iett_daily_journeys"

    date = Column(Date, primary_key=True)
    line_code = Column(String, primary_key=True, index=True)
    journeys = Column(Integer, nullable=False)


# --- Mobile app notifications (no accounts: devices register anonymously by push token) ---

class Device(Base):
    __tablename__ = "devices"

    id = Column(String, primary_key=True)
    push_token = Column(String, unique=True, nullable=False)
    platform = Column(String, nullable=False, default="ios")
    locale = Column(String, nullable=False, default="tr")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Subscription(Base):
    """`line_disruption` → line code, `station_outage` → network station id."""
    __tablename__ = "subscriptions"

    device_id = Column(String, primary_key=True)
    kind = Column(String, primary_key=True)
    target = Column(String, primary_key=True)


class Alarm(Base):
    """One-off "tell me when my bus is N minutes away" at a stop."""
    __tablename__ = "alarms"

    id = Column(String, primary_key=True)
    device_id = Column(String, nullable=False, index=True)
    stop_code = Column(String, nullable=False)
    line_code = Column(String, nullable=False)
    direction = Column(String(1), nullable=False)
    threshold_min = Column(Integer, nullable=False)
    stop_name = Column(String, nullable=False, default="")
    line_label = Column(String, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    fired_at = Column(DateTime(timezone=True), nullable=True)
    cancelled = Column(Integer, nullable=False, default=0)


class NotifyState(Base):
    """Last seen disruptions / outages, to notify only on changes."""
    __tablename__ = "notify_state"

    key = Column(String, primary_key=True)
    value = Column(JSON, nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class NotificationLog(Base):
    __tablename__ = "notification_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    device_id = Column(String, nullable=False, index=True)
    kind = Column(String, nullable=False)
    target = Column(String, nullable=False)
    sent_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
