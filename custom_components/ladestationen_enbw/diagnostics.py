"""Allowlisted troubleshooting data without keys, IDs or location."""

from .const import DOMAIN
from .shared import async_load_settings


async def async_get_config_entry_diagnostics(hass, entry):
    settings = await async_load_settings(hass)
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    result = {"scan_interval": settings.get("scan_interval"), "loaded": coordinator is not None}
    if coordinator:
        result.update(
            last_success=coordinator.last_success.isoformat() if coordinator.last_success else None,
            online=coordinator.last_update_success,
            failures=coordinator.failures,
            response_ms=coordinator.elapsed_ms,
            connectors={kind: len(points) for kind, points in coordinator.groups.items()},
        )
    return result
