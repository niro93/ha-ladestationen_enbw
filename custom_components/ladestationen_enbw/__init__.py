"""EnBW charging station integration."""

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed

from .api import EnbwApi, EnbwApiError
from .const import (
    CONF_API_KEY,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_OPERATOR,
    CONF_SCAN_INTERVAL,
    CONF_STATION_ID,
    CONF_STATION_LATITUDE,
    CONF_STATION_LONGITUDE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    PLATFORMS,
    SEARCH_RADIUS_KM,
)
from .coordinator import StationCoordinator
from .shared import (
    api_client, async_load_settings, async_remove_settings, async_save_settings,
    local_options,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a station entry."""
    settings = await async_load_settings(hass)
    if not settings.get(CONF_API_KEY):
        # Migrate existing per-entry settings to shared integration settings.
        settings = {
            CONF_API_KEY: entry.options.get(CONF_API_KEY)
            or entry.data.get(CONF_API_KEY),
            CONF_SCAN_INTERVAL: entry.options.get(
                CONF_SCAN_INTERVAL,
                entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ),
        }
        if not settings[CONF_API_KEY]:
            raise ConfigEntryAuthFailed("API-Schlüssel fehlt")
        await async_save_settings(hass, settings)

    api = api_client(hass, settings[CONF_API_KEY])
    interval = max(
        MIN_SCAN_INTERVAL,
        min(MAX_SCAN_INTERVAL, int(settings.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))),
    )
    if settings.get(CONF_SCAN_INTERVAL) != interval:
        settings = {**settings, CONF_SCAN_INTERVAL: interval}
        await async_save_settings(hass, settings)
    coordinator = StationCoordinator(hass, entry, api, interval)
    await coordinator.async_config_entry_first_refresh()
    data = local_options(entry.data)
    options = local_options(entry.options)
    coords = _coordinates_from_payload(coordinator.data)
    if coords is None:
        coords = _coordinates_from_payload({
            "lat": data.get(CONF_STATION_LATITUDE),
            "lon": data.get(CONF_STATION_LONGITUDE),
        })
    operator = coordinator.data.get("operator") or data.get(CONF_OPERATOR)
    if not operator and " · " in entry.title:
        operator = entry.title.split(" · ", 1)[0]
    if coords is None:
        coords = await _async_find_station_coordinates(api, entry)
    if coords:
        data[CONF_STATION_LATITUDE], data[CONF_STATION_LONGITUDE] = coords
    if isinstance(operator, str) and operator:
        data[CONF_OPERATOR] = operator
    if data != entry.data or options != entry.options:
        hass.config_entries.async_update_entry(entry, data=data, options=options)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _coordinates_from_payload(payload: dict) -> tuple[float, float] | None:
    """Extract coordinates from an EnBW station response."""
    if not isinstance(payload, dict):
        return None
    for latitude_key, longitude_key in (("lat", "lon"), ("latitude", "longitude")):
        try:
            lat, lon = float(payload[latitude_key]), float(payload[longitude_key])
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return lat, lon
        except (KeyError, TypeError, ValueError):
            continue
    return None


async def _async_find_station_coordinates(api: EnbwApi, entry: ConfigEntry):
    """Look up exact coordinates for an existing station entry."""
    try:
        stations = await api.nearby(
            float(entry.data[CONF_LATITUDE]),
            float(entry.data[CONF_LONGITUDE]),
            SEARCH_RADIUS_KM,
        )
    except (EnbwApiError, KeyError, TypeError, ValueError):
        _LOGGER.debug("Could not look up map coordinates for %s", entry.title)
        return None

    station_id = str(entry.data[CONF_STATION_ID])
    station = next(
        (item for item in stations if str(item.get("stationId")) == station_id),
        None,
    )
    return _coordinates_from_payload(station) if station else None


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove shared settings after the final station entry is deleted."""
    if not any(e.entry_id != entry.entry_id for e in hass.config_entries.async_entries(DOMAIN)):
        await async_remove_settings(hass)
