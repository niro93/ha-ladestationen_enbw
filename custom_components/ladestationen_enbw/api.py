"""Async client for EnBW's public charging-station endpoints."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import time

import aiohttp

API_BASE = "https://api.emp.emob-enbw.com/emobility-public-api/api/v1"
GEOCODING_URL = "https://nominatim.openstreetmap.org/search"
_GEOCODE_CACHE: dict[str, tuple[float, float]] = {}
_GEOCODE_LOCK = asyncio.Lock()
_LAST_GEOCODE_REQUEST = 0.0


class EnbwApiError(Exception):
    """Error communicating with EnBW."""


class EnbwRateLimit(EnbwApiError):
    """Requests must wait until the shared cooldown expires."""

    def __init__(self, seconds: int):
        super().__init__("EnBW begrenzt die Anfragen (HTTP 429)")
        self.seconds = seconds


def retry_delay(value: str | None) -> int:
    """Accept seconds or an HTTP date. Fall back to five minutes."""
    if value:
        try:
            if value.strip().isascii() and value.strip().isdigit():
                return max(1, min(int(value), 2**31 - 1))
            deadline = parsedate_to_datetime(value)
            return max(1, math.ceil((deadline - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            pass
    return 300


class RequestGate:
    """Space EnBW calls across all entries in one HA instance."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.next_request = 0.0
        self.blocked_until = 0.0

    async def wait(self):
        delay = self.blocked_until - time.monotonic()
        if delay > 0:
            raise EnbwRateLimit(math.ceil(delay))
        await asyncio.sleep(max(0, self.next_request - time.monotonic()))
        delay = self.blocked_until - time.monotonic()
        if delay > 0:
            raise EnbwRateLimit(math.ceil(delay))
        self.next_request = time.monotonic() + 1


class EnbwAuthError(EnbwApiError):
    """The supplied API key was rejected."""


class EnbwGeocodingError(Exception):
    """The address could not be converted to coordinates."""


class EnbwApi:
    """Small API wrapper."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str, gate: RequestGate) -> None:
        self._gate = gate
        self._session = session
        self._headers = {
            "User-Agent": "Home Assistant",
            "Accept": "application/json",
            "Origin": "https://www.enbw.com",
            "Referer": "https://www.enbw.com/",
            "Ocp-Apim-Subscription-Key": api_key,
        }

    async def geocode_address(self, address: str) -> tuple[float, float]:
        """Resolve one user-entered address with OpenStreetMap Nominatim."""
        global _LAST_GEOCODE_REQUEST
        cache_key = " ".join(address.casefold().split())
        if not cache_key:
            raise EnbwGeocodingError("Address is empty")
        if cache_key in _GEOCODE_CACHE:
            return _GEOCODE_CACHE[cache_key]

        async with _GEOCODE_LOCK:
            if cache_key in _GEOCODE_CACHE:
                return _GEOCODE_CACHE[cache_key]
            wait_seconds = 1 - (time.monotonic() - _LAST_GEOCODE_REQUEST)
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
            _LAST_GEOCODE_REQUEST = time.monotonic()
            try:
                async with self._session.get(
                    GEOCODING_URL,
                    params={"q": address, "format": "jsonv2", "limit": 1},
                    headers={
                        "User-Agent": "Ladestationen-EnBW (https://github.com/niro93/ha-ladestationen_enbw)",
                        "Accept": "application/json",
                        "Accept-Language": "de",
                    },
                    timeout=15,
                ) as response:
                    response.raise_for_status()
                    results = await response.json()
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise EnbwGeocodingError("Could not geocode address") from err

        if not isinstance(results, list) or not results:
            raise EnbwGeocodingError("Address not found")
        try:
            latitude = float(results[0]["lat"])
            longitude = float(results[0]["lon"])
        except (KeyError, TypeError, ValueError) as err:
            raise EnbwGeocodingError("Invalid geocoding response") from err

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise EnbwGeocodingError("Invalid coordinates")
        result = (latitude, longitude)
        _GEOCODE_CACHE[cache_key] = result
        return result

    async def _get(self, url: str):
        async with self._gate.lock:
            await self._gate.wait()
        try:
            async with self._session.get(url, headers=self._headers, timeout=20) as response:
                if response.status in (401, 403):
                    raise EnbwAuthError("API-Schlüssel abgelehnt")
                if response.status == 429:
                    delay = retry_delay(response.headers.get("Retry-After"))
                    self._gate.blocked_until = max(self._gate.blocked_until, time.monotonic() + delay)
                    raise EnbwRateLimit(delay)
                if response.status == 404:
                    raise EnbwApiError("Station oder API-Endpunkt nicht gefunden (404)")
                if response.status >= 400:
                    raise EnbwApiError(f"EnBW meldet HTTP {response.status}")
                return await response.json()
        except TimeoutError as err:
            raise EnbwApiError("Zeitüberschreitung bei EnBW") from err
        except (aiohttp.ClientError, ValueError) as err:
            raise EnbwApiError("EnBW nicht erreichbar oder Antwort ungültig") from err

    async def station(self, station_id: str) -> dict:
        data = await self._get(f"{API_BASE}/chargestations/{station_id}")
        if not isinstance(data, dict):
            raise EnbwApiError("Ungültige Stationsantwort")
        return data

    async def nearby(self, latitude: float, longitude: float, radius_km: float) -> list[dict]:
        # The endpoint accepts a bounding box. Expand longitude for latitude.
        lat_delta = radius_km / 111.0
        lon_delta = radius_km / max(111.0 * abs(math.cos(math.radians(latitude))), 1)
        params = (
            f"?fromLat={latitude-lat_delta}&toLat={latitude+lat_delta}"
            f"&fromLon={longitude-lon_delta}&toLon={longitude+lon_delta}"
            "&grouping=false&groupingDivisor=15"
        )
        data = await self._get(f"{API_BASE}/chargestations{params}")
        if not isinstance(data, list):
            raise EnbwApiError("Ungültige Antwort der Stationssuche")
        return [item for item in data if isinstance(item, dict)]
