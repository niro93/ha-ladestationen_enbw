"""Persistent integration-wide settings shared by all station entries."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .api import EnbwApi, RequestGate
from .const import CONF_API_KEY, CONF_SCAN_INTERVAL, DOMAIN

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}_settings"
DATA_SETTINGS = f"{DOMAIN}_shared_settings"
DATA_STORE = f"{DOMAIN}_settings_store"


def _get_store(hass: HomeAssistant) -> Store:
    """Return the persistent settings store."""
    store = hass.data.get(DATA_STORE)
    if store is None:
        store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        hass.data[DATA_STORE] = store
    return store


async def async_load_settings(hass: HomeAssistant) -> dict:
    """Load shared settings, using the in-memory copy after the first read."""
    if DATA_SETTINGS not in hass.data:
        hass.data[DATA_SETTINGS] = await _get_store(hass).async_load() or {}
    return hass.data[DATA_SETTINGS]


async def async_save_settings(hass: HomeAssistant, settings: dict) -> None:
    """Persist shared settings and update the in-memory copy."""
    await _get_store(hass).async_save(settings)
    hass.data[DATA_SETTINGS] = settings


async def async_remove_settings(hass: HomeAssistant) -> None:
    """Remove persisted and cached integration-wide settings."""
    await _get_store(hass).async_remove()
    hass.data.pop(DATA_SETTINGS, None)
    hass.data.pop(DATA_STORE, None)
    hass.data.pop(f"{DOMAIN}_gate", None)


def api_client(hass: HomeAssistant, key: str) -> EnbwApi:
    """Use the same throttle for setup, options and regular refreshes."""
    gate = hass.data.setdefault(f"{DOMAIN}_gate", RequestGate())
    return EnbwApi(async_get_clientsession(hass), key, gate)


def local_options(values):
    """Remove redundant global values from older entries."""
    return {k: v for k, v in values.items() if k not in (CONF_API_KEY, CONF_SCAN_INTERVAL)}


async def apply_settings(hass, settings, skip=None):
    """Reload stations only when global settings actually changed."""
    if settings == await async_load_settings(hass):
        return
    await async_save_settings(hass, settings)
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id != skip and not entry.disabled_by:
            hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
