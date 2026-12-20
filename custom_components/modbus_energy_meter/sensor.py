"""Energy counters, active power and diagnostics of the meter."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MeterConfigEntry, MeterCoordinator
from .entity import MeterEntity
from .models import MeterValue

# Read-only: the coordinator reads every value.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: MeterConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(MeterSensor(coordinator, value) for value in coordinator.values)


class MeterSensor(MeterEntity, SensorEntity):
    def __init__(self, coordinator: MeterCoordinator, value: MeterValue) -> None:
        super().__init__(coordinator, value.key)
        self.key = value.key
        self._attr_translation_key = value.key
        self._attr_device_class = value.device_class
        self._attr_state_class = value.state_class
        self._attr_native_unit_of_measurement = value.unit
        self._attr_suggested_display_precision = value.precision
        self._attr_entity_registry_enabled_default = value.enabled
        if value.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.get(self.key)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None
