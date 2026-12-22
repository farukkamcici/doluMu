"""
Metro Istanbul Backend API Router.

Every answer comes from what is stored here. No request asks Metro Istanbul: İBB never answers a server
abroad, so each one waited for the timeout, and with it the whole engine.

Endpoints:
    POST /metro/schedule - The stored timetable of a station
    POST /metro/duration - Always 503: travel times are not stored

Author: Backend Team
Date: 2025-12-08
"""

from fastapi import APIRouter, HTTPException, Body, Depends
import logging
from typing import List, Optional
from sqlalchemy.orm import Session

from ..schemas import (
    TimeTableRequest,
    MetroLineStationsResponse,
    MetroStationAccessibility,
    MetroStationInfo
)
from ..services.metro_service import metro_service
from ..services.metro_schedule_cache import metro_schedule_cache_service
from ..db import get_db
from ..models import AdminUser, MetroScheduleCache
from ..auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/metro", tags=["Metro"])


# ============================================================================
# ENDPOINT 0: STATIC TOPOLOGY (GET /metro/topology)
# ============================================================================

@router.get(
    "/topology",
    summary="Get Metro Topology",
    description="""
    Returns complete metro network topology with stations, coordinates, and directions.
    
    **Data Source:** Static file (metro_topology.json) loaded at startup
    
    **Use Case:** Frontend map rendering, station lookups, direction selection
    
    **Response Structure:**
    - lines: Dict of metro lines keyed by code (M1A, F1, etc.)
    - Each line contains: id, name, description, color, first_time, last_time, stations[]
    - Each station contains: id, name, coordinates, accessibility, directions[]
    
    **Performance:** Served from in-memory cache (instant response)
    """
)
async def get_metro_topology():
    """
    Get complete metro network topology.
    
    Returns:
        Topology dict with lines, stations, and metadata
        
    Raises:
        HTTPException 500: If topology file is missing or invalid
    """
    try:
        topology = metro_service.get_topology()
        return topology
    except Exception as e:
        logger.error(f"Failed to load metro topology: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to load metro topology"
        )


@router.get(
    "/lines/{line_code}",
    summary="Get Single Metro Line",
    description="""
    Get detailed information for a specific metro line.
    
    **Path Parameter:**
    - line_code: Metro line code (e.g., M1A, M2, F1)
    
    **Returns:** Line data with all stations, coordinates, and directions
    """
)
async def get_metro_line(line_code: str):
    """
    Get specific metro line data.
    
    Args:
        line_code: Line code (M1A, M2, etc.)
        
    Returns:
        Line data dict
        
    Raises:
        HTTPException 404: Line not found
    """
    line_data = metro_service.get_line(line_code)
    
    if not line_data:
        raise HTTPException(
            status_code=404,
            detail=f"Metro line '{line_code}' not found"
        )
    
    return line_data


@router.get(
    "/lines/{line_code}/coordinates",
    summary="Get Line Coordinates for Map Polyline",
    description="""
    Get ordered coordinate pairs for drawing metro line on map.
    
    **Use Case:** Draw polyline connecting all stations in order
    
    **Returns:** List of [lat, lng] pairs
    """
)
async def get_line_coordinates(line_code: str):
    """
    Get line coordinates for map rendering.
    
    Args:
        line_code: Line code
        
    Returns:
        List of [lat, lng] coordinate pairs
        
    Raises:
        HTTPException 404: Line not found
    """
    coordinates = metro_service.get_line_coordinates(line_code)
    
    if not coordinates:
        raise HTTPException(
            status_code=404,
            detail=f"No coordinates found for line '{line_code}'"
        )
    
    return {"line_code": line_code, "coordinates": coordinates}


@router.get(
    "/lines/{line_code}/stations",
    summary="Get ordered station list for a metro line",
    response_model=MetroLineStationsResponse,
    description="""
    Ordered stations of a line with coordinates, facilities and directions, from the stored topology
    (metro_topology.json, refreshed monthly); `updated_at` says when it was read from Metro Istanbul.
    The topology knows whether a station has lifts and escalators, not how many: a count is 0 or null (unknown).
    """
)
async def get_line_stations(line_code: str):
    # Not asked live: İBB does not answer foreign addresses, so on the server every line waited 10 s for a 502.
    line_data = metro_service.get_line(line_code)
    if not line_data:
        raise HTTPException(status_code=404, detail=f"Metro line '{line_code}' not found")

    stored = sorted(metro_service.get_stations(line_code), key=lambda s: s['order'])
    if not stored:
        logger.error("No stored stations for metro line %s", line_code)
        raise HTTPException(status_code=503, detail=f"No station data stored for metro line '{line_code}'")

    stations: List[MetroStationInfo] = []
    for station in stored:
        facilities = station['accessibility']
        stations.append(MetroStationInfo(
            id=station['id'],
            name=station['name'],
            description=station.get('description'),
            order=station['order'],
            coordinates=station.get('coordinates'),
            accessibility=MetroStationAccessibility(
                has_elevator=facilities['elevator'],
                has_escalator=facilities['escalator'],
                elevator_count=None if facilities['elevator'] else 0,
                escalator_count=None if facilities['escalator'] else 0,
                has_baby_room=facilities['babyRoom'],
                has_wc=facilities['wc'],
                has_masjid=facilities['masjid']
            ),
            directions=station.get('directions')
        ))

    return MetroLineStationsResponse(
        line_code=line_code,
        line_id=line_data['id'],
        updated_at=metro_service.get_topology().get('metadata', {}).get('generated_at'),
        stations=stations
    )


@router.get(
    "/stations/search",
    summary="Search Stations by Name",
    description="""
    Search for metro stations across all lines by name.
    
    **Query Parameter:**
    - q: Search query (case-insensitive)
    
    **Returns:** List of matching stations with their line info
    """
)
async def search_stations(q: str):
    """
    Search for stations by name.
    
    Args:
        q: Search query
        
    Returns:
        List of matching stations with line context
    """
    if not q or len(q) < 2:
        raise HTTPException(
            status_code=400,
            detail="Search query must be at least 2 characters"
        )
    
    results = metro_service.find_station_by_name(q)
    
    return {
        "query": q,
        "results": results,
        "count": len(results)
    }


# ============================================================================
# ENDPOINT 1: LIVE TRAIN SCHEDULE (POST /metro/schedule)
# ============================================================================

@router.post(
    "/schedule",
    summary="Get Metro Train Schedule",
    description="""
    The newest stored timetable of a station and direction, whatever its age; `ValidFor` is the day it was read for.
    503 when none is stored. Metro Istanbul is never asked.
    """
)
def get_train_schedule(
    request: TimeTableRequest = Body(...),
    db: Session = Depends(get_db)
):
    # At any age: `ValidFor` says for which day it was read.
    payload, _, record = metro_schedule_cache_service.get_cached_schedule(
        db, request.BoardingStationId, request.DirectionId, max_stale_days=None
    )
    if payload:
        return {**payload, "ValidFor": record.valid_for.isoformat()}
    if not metro_schedule_cache_service.get_pair_metadata(request.BoardingStationId, request.DirectionId):
        raise HTTPException(status_code=404, detail="Station/direction combination not found in topology")
    raise HTTPException(status_code=503, detail="No timetable stored for this station and direction")


# ============================================================================
# ENDPOINT 2: TRAVEL DURATION (POST /metro/duration)
# ============================================================================

@router.post("/duration", summary="Travel times between stations: not available")
async def get_travel_duration():
    raise HTTPException(status_code=503, detail="Travel times between stations are not stored")


# ============================================================================
# ADMIN ENDPOINTS: CACHE MANAGEMENT
# ============================================================================

@router.post(
    "/admin/clear-cache",
    summary="Clear Metro Data Cache",
    description="Admin endpoint to manually clear metro-related caches",
    tags=["Admin", "Metro"]
)
async def clear_metro_cache(
    cache_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: AdminUser = Depends(get_current_user),
):
    """
    Clear metro data caches.
    
    Args:
        cache_type: Optional filter - 'schedule' or None for all
        
    Returns:
        Success message with cleared cache stats
    """
    cleared = []
    
    if cache_type in [None, 'schedule']:
        deleted = db.query(MetroScheduleCache).delete()
        db.commit()
        cleared.append(f"schedule ({deleted} rows)")
    
    logger.info(f"Cleared metro caches: {', '.join(cleared)}")
    
    return {
        "success": True,
        "message": f"Cleared caches: {', '.join(cleared)}"
    }


@router.post(
    "/admin/reload-topology",
    summary="Reload Metro Topology",
    description="Force reload of metro_topology.json from disk",
    tags=["Admin", "Metro"]
)
async def reload_topology(
    current_user: AdminUser = Depends(get_current_user),
):
    """
    Reload metro topology from file.
    
    Use this after manually updating metro_topology.json.
    
    Returns:
        Success message with topology metadata
    """
    try:
        metro_service.reload_topology()
        metadata = metro_service.get_metadata()
        
        return {
            "success": True,
            "message": "Metro topology reloaded successfully",
            "metadata": metadata
        }
    except Exception as e:
        logger.error(f"Failed to reload topology: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to reload topology: {str(e)}"
        )
