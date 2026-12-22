"""Sensors for EnBW charging stations."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_OPERATOR,
    CONF_PLUG_TYPES,
    CONF_SHOW_LOCATION,
    CONF_SHOW_COUNTS,
    CONF_SHOW_POINTS,
    CONF_STATION_ID,
    CONF_STATION_LATITUDE,
    CONF_STATION_LONGITUDE,
    CONF_STATION_NAME,
    DOMAIN,
)
from .helpers import CONNECTOR_TYPES, station_model

PLUG_TYPE_NAMES = {
    "CCS": "CCS",
    "TYPE2": "Typ 2",
    "CHADEMO": "CHAdeMO",
}
PLUG_TYPE_ICONS = {
    "CCS": "mdi:ev-plug-ccs2",
    "TYPE2": "mdi:ev-plug-type2",
    "CHADEMO": "mdi:ev-plug-chademo",
}
COUNT_TYPES = ("total", "available")
COUNT_NAMES = {
    "total": "Ladepunkte gesamt",
    "available": "Ladepunkte frei",
}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback):
    """Keep station and entity identifiers stable across updates."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    station_id = str(entry.data[CONF_STATION_ID])
    options = entry.options
    selected = options.get(CONF_PLUG_TYPES, CONNECTOR_TYPES)
    device = {
        "identifiers": {(DOMAIN, station_id)},
        "name": entry.data[CONF_STATION_NAME],
        "model": station_model(coordinator.groups),
        "manufacturer": None,
    }
    registry = er.async_get(hass)
    added = set()
    numbers = {kind: 0 for kind in CONNECTOR_TYPES}

    def enabled(uid):
        suffix = uid.removeprefix(f"{station_id}_")
        if suffix == "location":
            return options.get(CONF_SHOW_LOCATION, True)
        kind, _, key = suffix.partition("_")
        if kind.upper() not in CONNECTOR_TYPES:
            return True
        field = CONF_SHOW_COUNTS if key in COUNT_TYPES else CONF_SHOW_POINTS
        return kind.upper() in selected and options.get(field, True)

    # Disable only by explicit selection. Never remove registry entries on API changes.
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.domain != "sensor" or not item.unique_id.startswith(f"{station_id}_"):
            continue
        suffix = item.unique_id.removeprefix(f"{station_id}_")
        if suffix != "location" and suffix.partition("_")[0].upper() not in CONNECTOR_TYPES:
            continue
        if not enabled(item.unique_id) and item.disabled_by is None:
            registry.async_update_entity(item.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
        elif enabled(item.unique_id) and item.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(item.entity_id, disabled_by=None)

    entities = []
    lat = entry.data.get(CONF_STATION_LATITUDE)
    lon = entry.data.get(CONF_STATION_LONGITUDE)
    if lat is not None and lon is not None and options.get(CONF_SHOW_LOCATION, True):
        entities.append(EnbwStationLocationSensor(device, station_id, lat, lon))
    for key in ("last_success", "connection", "response_time", "failures", "station_id", "operator"):
        entities.append(StationDiagnostic(coordinator, device, key, entry.data.get(CONF_OPERATOR)))
    async_add_entities(entities)

    @callback
    def discover():
        if not coordinator.last_update_success:
            return
        new = []
        for kind, points in coordinator.groups.items():
            if kind not in selected:
                continue
            prefix = f"{station_id}_{kind.lower()}_"
            if options.get(CONF_SHOW_COUNTS, True):
                for count in COUNT_TYPES:
                    uid = prefix + count
                    if uid not in added:
                        new.append(EnbwCountSensor(coordinator, device, uid, kind, count))
                        added.add(uid)
            if options.get(CONF_SHOW_POINTS, True):
                for index, point in enumerate(points, 1):
                    uid = prefix + str(point.get("evseId") or index)
                    if uid not in added:
                        numbers[kind] += 1
                        new.append(EnbwChargePointSensor(
                            coordinator, device, uid, point, index, kind, numbers[kind]
                        ))
                        added.add(uid)
        if new:
            async_add_entities(new)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


class EnbwStationLocationSensor(SensorEntity):
    """Static marker, independent of availability polls."""

    _attr_has_entity_name = True
    _attr_translation_key = "station_location"
    _attr_icon = "mdi:map-marker"
    _attr_should_poll = False
    _attr_native_value = "Standort"

    def __init__(self, device, station_id, lat, lon):
        self._attr_device_info = device
        self._attr_unique_id = f"{station_id}_location"
        self._attr_extra_state_attributes = {"latitude": lat, "longitude": lon}


class StationDiagnostic(CoordinatorEntity, SensorEntity):
    """Station diagnostics remain readable during outages."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, device, key, operator):
        super().__init__(coordinator)
        self._attr_device_info = device
        self._attr_unique_id = f"{coordinator.station_id}_{key}"
        self._attr_translation_key = key
        self._attr_entity_registry_enabled_default = key == "last_success"
        self._key = key
        self._operator = operator
        if key == "connection":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ["online", "offline"]
        elif key == "last_success":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        elif key == "response_time":
            self._attr_native_unit_of_measurement = "ms"

    @property
    def available(self):
        return True

    @property
    def native_value(self):
        if self._key == "connection":
            return "online" if self.coordinator.last_update_success else "offline"
        if self._key == "operator":
            return self._operator or None
        if self._key == "response_time":
            return self.coordinator.elapsed_ms
        return getattr(self.coordinator, self._key)


class EnbwCountSensor(CoordinatorEntity, SensorEntity):
    """Use the shared station snapshot."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, device, uid, kind, count):
        super().__init__(coordinator)
        self._attr_device_info = device
        self._attr_unique_id = uid
        self._plug_type = kind
        self._count_type = count
        self._attr_icon = PLUG_TYPE_ICONS[kind]
        self._attr_name = f"{PLUG_TYPE_NAMES[kind]} {COUNT_NAMES[count]}"

    @property
    def available(self):
        return super().available and self._plug_type in self.coordinator.groups

    @property
    def native_value(self):
        if self._count_type == "total":
            return len(self.coordinator.groups.get(self._plug_type, ()))
        return self.coordinator.free.get(self._plug_type)


class EnbwChargePointSensor(CoordinatorEntity, SensorEntity):
    """Status of one EVSE for one connector type."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_translation_key = "charge_point_status"
    _attr_options = ["occupied", "available", "unknown", "out_of_service", "blocked"]

    def __init__(self, coordinator, device, uid, point, index, kind, number):
        super().__init__(coordinator)
        self._attr_device_info = device
        self._attr_unique_id = uid
        self._number = number
        self._index = index
        self._evse_id = point.get("evseId")
        self._plug_type = kind
        self._attr_icon = PLUG_TYPE_ICONS[kind]

    @property
    def translation_placeholders(self) -> dict[str, str]:
        """Return localized connector labels for the entity name."""
        return {
            "index": str(self._number),
            "plug_type": PLUG_TYPE_NAMES[self._plug_type],
        }

    def _point(self):
        if self._evse_id:
            return self.coordinator.by_id.get((self._plug_type, self._evse_id))
        points = self.coordinator.groups.get(self._plug_type, ())
        return points[self._index - 1] if len(points) >= self._index else None

    @property
    def available(self):
        return super().available and self._point() is not None

    @property
    def native_value(self) -> str:
        """Return the translated status key for the enum sensor."""
        point = self._point()
        status = point.get("status", "UNKNOWN") if point else "UNKNOWN"
        return {
            "OCCUPIED": "occupied",
            "AVAILABLE": "available",
            "UNKNOWN": "unknown",
            "OUT_OF_SERVICE": "out_of_service",
            "BLOCKED": "blocked",
        }.get(status, "unknown")
