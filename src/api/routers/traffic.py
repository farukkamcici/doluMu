from fastapi import APIRouter
from fastapi.responses import JSONResponse
import httpx
from datetime import datetime
from time import monotonic
import asyncio
from typing import Optional
from zoneinfo import ZoneInfo

router = APIRouter()

# Cache storage
_traffic_cache: Optional[dict] = None
_cache_timestamp: Optional[datetime] = None
CACHE_TTL_SECONDS = 300  # 5 minutes
_retry_at = 0.0
_short_retry = False
_pending: Optional[asyncio.Task[JSONResponse]] = None


def _failed(now: datetime) -> JSONResponse:
    return JSONResponse({"percent": None, "source": "IMM_UYM", "updatedAt": now.isoformat(), "error": "fetch_failed"})


async def _latest_from_history(client: httpx.AsyncClient, now: datetime):
    """Newest value of the 5-minute traffic index history, if it is less than two hours old."""
    try:
        res = await client.get(
            "https://tkmservices.ibb.gov.tr/web/api/TrafficData/v1/TrafficIndexHistory/1/5M",
            headers={"User-Agent": "IstanbulTransportApp/1.0"},
        )
        res.raise_for_status()
        rows = res.json()
        if not rows:
            return None
        latest = max(rows, key=lambda r: r.get("TrafficIndexDate", ""))
        # Timestamps are Istanbul local time; the history runs about half an hour behind.
        stamp = datetime.fromisoformat(latest["TrafficIndexDate"])
        local_now = datetime.now(ZoneInfo("Europe/Istanbul")).replace(tzinfo=None)
        if abs((local_now - stamp).total_seconds()) > 7200:
            return None
        return latest.get("TrafficIndex") or None
    except Exception:  # noqa: BLE001 - the live value is still returned (as missing)
        return None


@router.get("/traffic/istanbul")
async def get_istanbul_traffic():
    """
    Proxy endpoint for Istanbul-wide traffic congestion index.
    
    Data source: IMM/UYM public traffic feed (used by city dashboards).
    Caches for 5 minutes to reduce load and respect unknown rate limits.
    """
    global _pending
    
    now = datetime.now()
    
    # Return cached data if still valid
    if _traffic_cache and _cache_timestamp:
        age = (now - _cache_timestamp).total_seconds()
        if age < CACHE_TTL_SECONDS:
            return JSONResponse(_traffic_cache)
    
    # This feed is on a different host from the transit APIs. Share concurrent
    # misses and retry independently, without serving an expired reading.
    if monotonic() < _retry_at:
        return _failed(now)
    if _pending is None or _pending.done():
        _pending = asyncio.create_task(_fetch_traffic(now))
    return await asyncio.shield(_pending)


async def _fetch_traffic(now: datetime) -> JSONResponse:
    global _traffic_cache, _cache_timestamp, _retry_at, _pending, _short_retry
    # Alternate quick and full handshakes during an outage. A recovered
    # connection may still take more than two seconds to establish.
    short = _short_retry
    _short_retry = False
    try:
        timeout = httpx.Timeout(10.0, connect=2.0 if short else 10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(
                "https://tkmservices.ibb.gov.tr/web/api/TrafficData/v1/TrafficIndex_Sc1_Cont",
                headers={"User-Agent": "IstanbulTransportApp/1.0"}
            )
            _retry_at = 0.0
            response.raise_for_status()
            data = response.json()
            
            # Extract traffic index (TI is primary, fallback to TI_Av)
            ti = data.get("TI")
            ti_av = data.get("TI_Av")
            percent = ti if ti else ti_av

            # The live feed sometimes reports all zeros for hours while the 5-minute history
            # keeps updating; a city-wide index of 0 is never real, so read the history then.
            if not percent:
                percent = await _latest_from_history(client, now)

            if not percent:
                return JSONResponse(
                    {"percent": None, "source": "IMM_UYM", "updatedAt": now.isoformat()},
                    status_code=200
                )
            
            # Build response
            result = {
                "percent": int(percent),
                "source": "IMM_UYM",
                "updatedAt": now.isoformat()
            }
            
            # Update cache
            _traffic_cache = result
            _cache_timestamp = now
            
            return JSONResponse(result)
            
    except httpx.HTTPStatusError:
        return JSONResponse(
            {"percent": None, "source": "IMM_UYM", "updatedAt": now.isoformat(), "error": "upstream_error"},
            status_code=200
        )
    except httpx.ConnectTimeout:
        _short_retry = not short
        _retry_at = monotonic() + 30
        return _failed(now)
    except Exception:
        _retry_at = 0.0
        return _failed(now)
    finally:
        _pending = None
