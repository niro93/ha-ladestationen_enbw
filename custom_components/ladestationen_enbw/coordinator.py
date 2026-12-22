"""One validated snapshot for all sensors at a station."""

from datetime import timedelta
import logging
from time import monotonic

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import EnbwApiError, EnbwAuthError, EnbwRateLimit
from .const import CONF_STATION_ID
from .helpers import index_points


class StationCoordinator(DataUpdateCoordinator):
    """Keep availability, indexes and diagnostics together."""

    def __init__(self, hass, entry, api, interval):
        self.api = api
        self.station_id = str(entry.data[CONF_STATION_ID])
        self.last_success = None
        self.elapsed_ms = None
        self.failures = 0
        self.groups = {}
        self.by_id = {}
        self.free = {}
        super().__init__(
            hass, logging.getLogger(__name__),
            name=f"EnBW {self.station_id}",
            update_interval=timedelta(seconds=interval),
        )

    def _record_failure(self):
        self.failures += 1
        # HA normally suppresses notifications for consecutive failures.
        if not self.last_update_success and self.last_success is not None:
            self.async_update_listeners()

    async def _async_update_data(self):
        started = monotonic()
        try:
            data = await self.api.station(self.station_id)
            groups = index_points(data)
        except EnbwAuthError as err:
            self._record_failure()
            raise ConfigEntryAuthFailed("EnBW hat den API-Schlüssel abgelehnt") from err
        except EnbwRateLimit as err:
            self._record_failure()
            # The shared gate also enforces the delay on older HA releases.
            if hasattr(UpdateFailed(""), "retry_after"):
                raise UpdateFailed(str(err), retry_after=err.seconds) from err
            raise UpdateFailed(str(err)) from err
        except (EnbwApiError, ValueError) as err:
            self._record_failure()
            raise UpdateFailed(str(err)) from err

        self.groups = groups
        self.by_id = {
            (kind, point["evseId"]): point
            for kind, points in groups.items()
            for point in points if point.get("evseId")
        }
        self.free = {
            kind: sum(p["status"] == "AVAILABLE" for p in points)
            for kind, points in groups.items()
        }
        self.last_success = dt_util.utcnow()
        self.elapsed_ms = round((monotonic() - started) * 1000)
        self.failures = 0
        return data
