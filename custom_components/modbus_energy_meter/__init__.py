"""Modbus RTU energy meters (Inepro PRO380, ABB DMTME)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .bus import acquire_bus, release_bus
from .cloud_mqtt import EntityMirror, async_withdraw, settings_from_options
from .const import CONF_MODEL, DOMAIN
from .coordinator import MeterConfigEntry, MeterCoordinator, entry_profile
from .models import MODELS

PLATFORMS = [Platform.SENSOR]


def _enabled_keys(hass: HomeAssistant, entry: MeterConfigEntry) -> set[str]:
    """Values to read: enabled sensors, plus the default ones not yet registered.

    Sensors of values that no longer exist (another profile was chosen) are removed.
    Enabling a sensor reloads the entry, so its registers are read from then on.
    """
    model = MODELS[entry.data[CONF_MODEL]]
    values = model.values_for(entry_profile(model, entry.data))
    prefix = f"{entry.entry_id}_"
    registry = er.async_get(hass)
    registered = {
        reg.unique_id.removeprefix(prefix): reg
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    current = {v.key for v in values}
    for key, reg in registered.items():
        if key not in current:
            registry.async_remove(reg.entity_id)
    for value in values:
        found = registered.get(value.key)
        if value.enabled and found is not None and found.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            # Enabled by default in a newer version: enable it, unless the user disabled it.
            registered[value.key] = registry.async_update_entity(found.entity_id, disabled_by=None)
    return {
        v.key for v in values
        if (registered[v.key].disabled_by is None if v.key in registered else v.enabled)
    }


async def async_setup_entry(hass: HomeAssistant, entry: MeterConfigEntry) -> bool:
    data = dict(entry.data)
    bus = acquire_bus(hass, data)
    coordinator = MeterCoordinator(hass, entry, bus, _enabled_keys(hass, entry))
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
