"""Diagnostics with connection details redacted."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import MeterConfigEntry

TO_REDACT = {
    "host", "serial_port", "unique_id", "title", "name", "serial_number",
    "mqtt_host", "mqtt_username", "mqtt_password", "mqtt_ca", "mqtt_cert", "mqtt_key",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MeterConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "model": coordinator.model.name,
        "firmware": coordinator.firmware,
        "update_interval": coordinator.update_interval.total_seconds() if coordinator.update_interval else None,
        "last_update_success": coordinator.last_update_success,
        "consecutive_failures": coordinator.failures,
        "read": [value.key for value in coordinator.read_values],
        "values": coordinator.data,
    }
