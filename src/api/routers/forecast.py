from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from datetime import date, datetime, timedelta, time as datetime_time
from typing import Dict, List, Literal, Optional
import logging
from ..db import get_db
from ..models import DailyForecast, TransportLine
from ..services.metro_service import metro_service
from ..services.planned_trips import by_planned_trips
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
router = APIRouter()


def _parse_time(time_str: str) -> Optional[datetime_time]:
    """
    Parse time string to time object.
    
    Args:
        time_str: Time string (e.g., "06:00", "23:30")
        
    Returns:
        time object or None if parsing fails
    """
    try:
        parts = time_str.strip().split(':')
        if len(parts) >= 2:
            hour = int(parts[0])
            minute = int(parts[1])
            return datetime_time(hour=hour, minute=minute)
    except Exception as e:
        logger.warning(f"Failed to parse time '{time_str}': {e}")
    return None


def _get_service_hours(line_code: str) -> Optional[Dict[str, Optional[int]]]:
    """
    First and last hour of a rail line, None for a line whose hours are not known here (buses and ferries).
    """
    try:
        # Special case: Marmaray - hardcoded service hours (06:00 - 00:00)
        if line_code == 'MARMARAY':
            return {
                "first_hour": 6,
                "last_hour": 0,
                "wraps_midnight": True,
                "has_service": True
            }
        
        if line_code == 'M1':
            line_code = 'M1A'  # The forecasts have one M1, the topology its two branches; both end just after midnight.

        # Metro / rail: use topology first/last time when available.
        if isinstance(line_code, str) and line_code and line_code[0] in ('M', 'F', 'T'):
            metro_line = metro_service.get_line(line_code)
            if metro_line:
                first_t = _parse_time(metro_line.get('first_time') or '')
                last_t = _parse_time(metro_line.get('last_time') or '')
                if first_t and last_t:
                    wraps = last_t < first_t
                    return {
                        "first_hour": first_t.hour,
                        "last_hour": last_t.hour,
                        "wraps_midnight": wraps,
                        "has_service": True
                    }

        return None  # buses and ferries: every hour is shown

    except Exception as e:
        logger.error(f"Error getting service hours for {line_code}: {e}")
        return None


def _is_hour_in_service(hour: int, service_hours: Optional[Dict[str, Optional[int]]]) -> bool:
    """
    Check if a given hour is within service hours.
    
    Includes +1 hour buffer after last departure to account for vehicles in transit.
    
    Args:
        hour: Hour to check (0-23)
        service_hours: Tuple of (first_hour, last_hour) or None
        
    Returns:
        True if in service, False otherwise
    """
    if service_hours is None:
        # No schedule data - assume in service (benefit of doubt)
        return True

    if not service_hours.get('has_service', True):
        return False

    first_hour = service_hours.get('first_hour')
    last_hour = service_hours.get('last_hour')
    wraps_midnight = service_hours.get('wraps_midnight', False)

    if first_hour is None or last_hour is None:
        return False

    # Add +1 hour buffer after last departure for vehicles in transit
    extended_last_hour = (last_hour + 1) % 24

    if not wraps_midnight:
        # Normal daytime service
        return first_hour <= hour <= min(23, last_hour + 1)

    # Wrap-around (e.g., 06:00 -> 00:30): service is [first..23] U [0..extended_last]
    return hour >= first_hour or hour <= extended_last_hour

class HourlyForecastResponse(BaseModel):
    hour: int = Field(..., ge=0, le=23, description="Hour of day (0-23)")
    predicted_value: Optional[float] = Field(None, ge=0, description="Predicted passenger count (null if out of service)")
    occupancy_pct: Optional[int] = Field(None, ge=0, le=100, description="Occupancy percentage (null if out of service or no trip leaves)")
    crowd_level: str = Field(..., description="Crowd level: Low, Medium, High, Very High, Unknown (no trip leaves), or Out of Service")
    max_capacity: int = Field(..., ge=0, description="Capacity of the hour's trips (Metrobüs: of all its codes together)")
    in_service: bool = Field(..., description="Whether the line is in service during this hour")
    trips_per_hour: Optional[int] = Field(None, ge=0, description="Number of scheduled trips of this line code (G+D combined; null if unknown, also for a 0 that is only estimated or, on 34, hides that other Metrobüs codes run)")
    vehicle_capacity: Optional[int] = Field(None, gt=0, description="Expected per-vehicle capacity")
    runs: Optional[bool] = Field(None, description="Buses: false only if it is known that none of the line is on its way in this hour; null if unknown")
    run_minutes: Optional[int] = Field(None, gt=0, description="Buses: planned minutes from the first stop to the last (240 if unknown)")

    class Config:
        json_schema_extra = {
            "example": {
                "hour": 8,
                "predicted_value": 65827.69,
                "occupancy_pct": 70,
                "crowd_level": "High",
                "max_capacity": 94091,
                "in_service": True,
                "trips_per_hour": 45,
                "vehicle_capacity": 100
            }
        }

@router.get("/forecast/{line_name}", response_model=List[HourlyForecastResponse])
def get_daily_forecast(
    line_name: str,
    target_date: date = Query(..., description="Target date in YYYY-MM-DD format"),
    direction: Optional[str] = Query(None, description="No effect; still sent by the clients."),
    trips: Literal["planned", "stored"] = Query("planned", description="`stored`: the occupancy as it was calculated before, for buses with one trip an hour. No client asks for it."),
    db: Session = Depends(get_db)
):
    """
    Retrieves the pre-calculated 24-hour forecast for a specific line and date.
    
    Marks the hours in which a rail line does not run as out-of-service.
    
    Args:
        line_name: Transport line identifier (e.g., '34', 'M2', '500T')
        target_date: Date for the forecast (YYYY-MM-DD)
        direction: No effect
        trips: `stored` gives the values of `daily_forecasts` as they are
    
    Returns:
        List of 24 hourly forecasts with crowd levels and predictions.
        Hours outside service times will have null predicted_value/occupancy_pct and in_service=False.
    
    Raises:
        HTTPException 400: Invalid line name or date range
        HTTPException 404: No forecast data available
        HTTPException 500: Server error
    """
    try:
        # Backwards-compatible aliasing: M1A/M1B share the same forecast rows as M1.
        # IMPORTANT: service-hours should still be computed from the requested line_name
        # (because M1A vs M1B topology hours/stops can differ).
        forecast_line_name = 'M1' if line_name in ('M1A', 'M1B') else line_name

        line_exists = db.query(TransportLine).filter(
            TransportLine.line_name == forecast_line_name
        ).first()
        
        if not line_exists:
            logger.warning(f"Forecast requested for non-existent line: {line_name}")
            raise HTTPException(
                status_code=404,
                detail=f"Transport line '{line_name}' not found. Please verify the line name."
            )
        
        max_date = datetime.now().date() + timedelta(days=7)
        if target_date > max_date:
            raise HTTPException(
                status_code=400,
                detail=f"Forecast date cannot be more than 7 days in the future. Requested: {target_date}, Max: {max_date}"
            )
        
        forecasts = db.query(DailyForecast).filter(
            DailyForecast.line_name == forecast_line_name,
            DailyForecast.date == target_date
        ).order_by(DailyForecast.hour).all()

        if not forecasts:
            logger.warning(f"No forecast data for line '{line_name}' on {target_date}")
            raise HTTPException(
                status_code=404,
                detail=f"No forecast available for line '{line_name}' on {target_date}. The batch forecast job may need to run."
            )
        
        if len(forecasts) != 24:
            logger.error(f"Incomplete forecast data for line '{line_name}' on {target_date}: {len(forecasts)}/24 hours")
        
        # Buses only: İETT runs replacement buses under a metro line's code.
        planned = by_planned_trips(db, line_name, forecasts, target_date) if trips == "planned" and line_exists.transport_type_id == 1 else {}

        # To mark out-of-service hours
        service_hours = _get_service_hours(line_name)
        
        # Process forecasts to mark out-of-service hours
        processed_forecasts = []
        for forecast in forecasts:
            hour = forecast.hour
            in_service = _is_hour_in_service(hour, service_hours)
            
            if in_service:
                # Normal forecast data
                processed_forecasts.append({
                    "hour": hour,
                    "predicted_value": forecast.predicted_value,
                    "occupancy_pct": forecast.occupancy_pct,
                    "crowd_level": forecast.crowd_level,
                    "max_capacity": forecast.max_capacity,
                    "in_service": True,
                    "trips_per_hour": forecast.trips_per_hour,
                    "vehicle_capacity": forecast.vehicle_capacity,
                    **planned.get(hour, {})
                })
            else:
                # Out of service - null the prediction values
                processed_forecasts.append({
                    "hour": hour,
                    "predicted_value": None,
                    "occupancy_pct": None,
                    "crowd_level": "Out of Service",
                    "max_capacity": forecast.max_capacity,
                    "in_service": False,
                    "trips_per_hour": forecast.trips_per_hour,
                    "vehicle_capacity": forecast.vehicle_capacity
                })
        
        return processed_forecasts
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching forecast for {line_name} on {target_date}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="An error occurred while fetching the forecast. Please try again later."
        )
