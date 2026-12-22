"""
Live list of İETT bus lines (GetHat_json).

The forecast database's line list comes from 2022–24 ridership data; about a fifth of those bus
lines no longer run. This registry lets jobs and search skip them. If İETT is unreachable it
returns None and callers fall back to the full database list. Refreshes run in a background thread,
so a caller (search) never waits on İETT's timeout.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Optional, Set

import requests

logger = logging.getLogger(__name__)

_URL = "https://api.ibb.gov.tr/iett/UlasimAnaVeri/HatDurakGuzergah.asmx"
_ENVELOPE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
    '<GetHat_json xmlns="http://tempuri.org/"><HatKodu></HatKodu></GetHat_json>'
    "</soap:Body></soap:Envelope>"
)
_TTL_SECONDS = 12 * 3600
# After a failed refresh, wait this long before trying again.
_RETRY_SECONDS = 10 * 60
_REFRESH_TIMEOUT_SECONDS = 30
# Sanity floor: a near-empty answer means İETT had a hiccup, not that lines were cancelled.
_MIN_LINES = 300


class IettLineRegistry:
    def __init__(self) -> None:
        self._codes: Optional[Set[str]] = None
        self._fetched_at = 0.0
        self._failed_at = 0.0
        # Until İETT has answered once it counts as unreachable: from abroad it never answers, and right after a
        # start every bus page would wait up to a minute to find that out.
        self._connect_timeout = True
        self._refresh_started: Optional[float] = None
        self._lock = threading.Lock()

    def _fetch(self) -> Set[str]:
        res = requests.post(
            _URL,
            data=_ENVELOPE.encode("utf-8"),
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '"http://tempuri.org/GetHat_json"'},
            timeout=_REFRESH_TIMEOUT_SECONDS,
        )
        res.raise_for_status()
        match = re.search(r"<GetHat_jsonResult>(.*?)</GetHat_jsonResult>", res.text, re.S)
        if not match:
            raise ValueError("GetHat_json: empty result")
        payload = json.loads(match.group(1).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">"))
        codes = {str(row["SHATKODU"]).strip() for row in payload if row.get("SHATKODU")}
        if len(codes) < _MIN_LINES:
            raise ValueError(f"GetHat_json returned only {len(codes)} lines")
        return codes

    def _refresh(self) -> None:
        try:
            codes = self._fetch()
            with self._lock:
                self._codes, self._fetched_at = codes, time.time()
                self._connect_timeout = False
            logger.info("İETT registry refreshed: %d active lines", len(codes))
        except Exception as exc:  # noqa: BLE001 - any failure means "unknown"
            with self._lock:
                self._failed_at = time.time()
                self._connect_timeout = isinstance(exc, requests.ConnectTimeout)
            logger.warning("İETT registry unavailable (%s); keeping %s", exc, "previous list" if self._codes else "no filter")
        finally:
            with self._lock:
                self._refresh_started = None

    def connection_unavailable(self) -> bool:
        """Only a connect timeout implicates the shared İETT host.

        Reuse the existing background refresh even if nobody searches for lines.
        A demand-driven retry may start late or stall. Hold misses for at most
        one request timeout from its start, without launching another refresh.
        """
        with self._lock:
            if not self._connect_timeout:
                return False
        self.active_codes()
        with self._lock:
            probing = self._refresh_started is not None and time.monotonic() - self._refresh_started < _REFRESH_TIMEOUT_SECONDS
            return self._connect_timeout and (probing or time.time() - self._failed_at < _RETRY_SECONDS)

    def active_codes(self) -> Optional[Set[str]]:
        """Codes of lines İETT runs today, or None when unknown (callers must not filter then)."""
        with self._lock:
            now = time.time()
            stale = self._codes is None or now - self._fetched_at >= _TTL_SECONDS
            if stale and self._refresh_started is None and now - self._failed_at >= _RETRY_SECONDS:
                self._refresh_started = time.monotonic()
                threading.Thread(target=self._refresh, name="iett-registry", daemon=True).start()
            return self._codes


iett_registry = IettLineRegistry()
