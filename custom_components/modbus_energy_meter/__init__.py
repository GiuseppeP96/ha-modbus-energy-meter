"""Modbus RTU energy meters (Inepro PRO380, ABB DMTME)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .bus import acquire_bus, release_bus
from .cloud_mqtt import EntityMirror, async_withdraw, settings_from_options
from .const import DOMAIN
from .coordinator import MeterConfigEntry, MeterCoordinator

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: MeterConfigEntry) -> bool:
    data = dict(entry.data)
    bus = acquire_bus(hass, data)
    coordinator = MeterCoordinator(hass, entry, bus)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        release_bus(hass, data)
        raise
    entry.async_on_unload(lambda: release_bus(hass, data))
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if (mqtt_settings := settings_from_options(entry.options)) is not None:
        mirror = EntityMirror(hass, entry, DOMAIN, mqtt_settings)
        await mirror.async_start()
        entry.async_on_unload(mirror.async_stop)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MeterConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the mirrored entities from the remote Home Assistant."""
    if (settings := settings_from_options(entry.options)) is not None:
        await async_withdraw(hass, entry.entry_id, DOMAIN, settings)
