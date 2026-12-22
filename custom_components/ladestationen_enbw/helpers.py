"""Helpers for EnBW charging-station data."""

from __future__ import annotations

from typing import Any

CONNECTOR_TYPES = ("CCS", "TYPE2", "CHADEMO")


def connector_type(connector: dict[str, Any]) -> str | None:
    """Map EnBW connector groups to the types supported by this integration."""
    raw_type = connector.get("chargePlugTypeGroup")
    if not isinstance(raw_type, str):
        return None

    plug_type = raw_type.strip().upper().replace("-", "_").replace(" ", "_")
    if plug_type.startswith("CCS") or plug_type in {"COMBO_2", "COMBO_TYPE_2"}:
        return "CCS"
    if plug_type in {"TYPE2", "TYPE_2", "TYPE_2_AC", "TYPE2_AC"}:
        return "TYPE2"
    if plug_type in {"CHADEMO", "CHA_DE_MO"}:
        return "CHADEMO"
    return None


def index_points(data: dict[str, Any]) -> dict[str, list[dict]]:
    """Validate a full snapshot before publishing it to any sensor."""
    points = data.get("chargePoints") if isinstance(data, dict) else None
    if not isinstance(points, list) or not points:
        raise ValueError("Keine Ladepunktdaten")
    result = {key: [] for key in CONNECTOR_TYPES}
    seen = set()
    for point in points:
        connectors = point.get("connectors") if isinstance(point, dict) else None
        if not isinstance(connectors, list) or not connectors:
            raise ValueError("Anschlussdaten fehlen")
        if not isinstance(point.get("status"), str) or not point["status"].strip():
            raise ValueError("Ladepunktstatus fehlt")
        evse = point.get("evseId")
        if evse is not None and not isinstance(evse, str):
            raise ValueError("Ungültige Ladepunkt-ID")
        if evse and evse in seen:
            raise ValueError("Doppelte Ladepunkt-ID")
        seen.add(evse)
        types = set()
        for connector in connectors:
            if not isinstance(connector, dict) or not isinstance(
                connector.get("chargePlugTypeGroup"), str
            ):
                raise ValueError("Steckertyp fehlt")
            types.add(connector_type(connector))
        for key in types - {None}:
            result[key].append(point)
    return {key: items for key, items in result.items() if items}


def station_model(groups: dict) -> str:
    """DC takes precedence at mixed stations."""
    if "CCS" in groups or "CHADEMO" in groups:
        return "DC-Ladesäule"
    return "AC-Ladesäule" if "TYPE2" in groups else "Ladesäule"
