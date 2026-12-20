"""Coordinator: the registers of the enabled values at every cycle, identity once at setup."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.sensor import SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .bus import BusError, BusResponseError, ModbusBus
from .const import (
    CONF_MODEL,
    CONF_PROFILE,
    CONF_SLAVE,
    DEFAULT_INTERVAL,
    DOMAIN,
    FAILURES_BEFORE_ISSUE,
    ISSUE_NOT_RESPONDING,
    ISSUE_REFUSED,
    OPT_INTERVAL,
)
from .models import MODELS, Encoding, MeterModel, MeterValue, decode, plan_blocks, read_value

_LOGGER = logging.getLogger(__name__)

# Consecutive lower readings after which a counter is taken as really reset.
BACKWARDS_ACCEPTED = 3

type MeterConfigEntry = ConfigEntry[MeterCoordinator]


def entry_profile(model: MeterModel, data: Mapping[str, Any]) -> str | None:
    """The profile chosen for the entry, or the model's first one."""
    profile = data.get(CONF_PROFILE)
    if profile in model.profiles:
        return str(profile)
    return model.profiles[0] if model.profiles else None


async def async_read_values(
    bus: ModbusBus, slave: int, model: MeterModel, values: tuple[MeterValue, ...]
) -> dict[str, float | None]:
    """Read the registers of `values` with as few requests as possible and decode them."""
    registers: dict[int, int] = {}
    for block in plan_blocks(model, values):
        words = await bus.read_registers(slave, block.address, block.count)
        registers.update(zip(range(block.address, block.address + block.count), words, strict=True))
    return {value.key: read_value(value, registers) for value in values}


class MeterCoordinator(DataUpdateCoordinator[dict[str, float | None]]):
    """Value key -> value in its unit, or None when the meter reports it as unavailable."""

    config_entry: MeterConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MeterConfigEntry, bus: ModbusBus,
        enabled_keys: set[str] | None = None,
    ) -> None:
        super().__init__(
            hass, _LOGGER, name=entry.title, config_entry=entry,
            update_interval=timedelta(seconds=entry.options.get(OPT_INTERVAL, DEFAULT_INTERVAL)),
        )
        self.bus = bus
        self.model = MODELS[entry.data[CONF_MODEL]]
        self.slave = int(entry.data[CONF_SLAVE])
        # Every value of the chosen profile gets a sensor; only enabled ones are read.
        self.values = self.model.values_for(entry_profile(self.model, entry.data))
        wanted = {v.key for v in self.values if v.enabled} if enabled_keys is None else enabled_keys
        self.read_values = tuple(v for v in self.values if v.key in wanted) or self.values[:1]
        self.failures = 0
        self.serial_number: str | None = None
        self.firmware: str | None = None
        # Last accepted counter values: a counter never goes back on a meter.
        self._counters: dict[str, float] = {}
        self._backwards: dict[str, int] = {}
        self._identified = False

    def _issue_id(self, kind: str) -> str:
        return f"{kind}_{self.config_entry.entry_id}"

    def _set_issue(self, kind: str | None) -> None:
        for other in (ISSUE_NOT_RESPONDING, ISSUE_REFUSED):
            if other != kind:
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(other))
        if kind is not None:
            ir.async_create_issue(
                self.hass, DOMAIN, self._issue_id(kind),
                is_fixable=False, severity=ir.IssueSeverity.WARNING,
                translation_key=kind,
                translation_placeholders={
                    "name": self.config_entry.title,
                    "model": self.model.name,
                    "slave": str(self.slave),
                },
            )

    async def _async_identify(self) -> None:
        """Serial number and firmware, when the model has them; failures are not errors."""
        self._identified = True
        try:
            if self.model.serial_register is not None:
                words = await self.bus.read_registers(self.slave, self.model.serial_register, 2)
                self.serial_number = f"{words[0]:04X}{words[1]:04X}"
            if self.model.firmware_register is not None:
                words = await self.bus.read_registers(self.slave, self.model.firmware_register, 2)
                self.firmware = f"{decode((words[0], words[1]), Encoding.FLOAT32):g}"
        except BusError as err:
            _LOGGER.debug("%s: identity not readable: %s", self.config_entry.title, err)

    def _check_counters(self, data: dict[str, float | None]) -> None:
        """A counter lower than before is a bad reading: keep the previous value.

        Home Assistant would take a lower total_increasing value as a meter reset
        and count the whole energy again in the statistics. A lower value that
        repeats for BACKWARDS_ACCEPTED readings is a real reset (meter replaced
        or cleared) and is accepted.
        """
        for value in self.read_values:
            if value.state_class is not SensorStateClass.TOTAL_INCREASING:
                continue
            key = value.key
            new, last = data[key], self._counters.get(key)
            if new is None or last is None or new >= last:
                self._backwards.pop(key, None)
                if new is not None:
                    self._counters[key] = new
                elif last is not None:
                    data[key] = last
                continue
            count = self._backwards.get(key, 0) + 1
            if count >= BACKWARDS_ACCEPTED:
                _LOGGER.warning("%s: %s reset from %s to %s", self.config_entry.title, key, last, new)
                self._backwards.pop(key)
                self._counters[key] = new
                continue
            self._backwards[key] = count
            _LOGGER.warning(
                "%s: %s went back from %s to %s; reading ignored",
                self.config_entry.title, key, last, new,
            )
            data[key] = last

    async def _async_update_data(self) -> dict[str, float | None]:
        try:
            data = await async_read_values(self.bus, self.slave, self.model, self.read_values)
        except BusError as err:
            self.failures += 1
            if self.failures >= FAILURES_BEFORE_ISSUE:
                refused = isinstance(err, BusResponseError)
                self._set_issue(ISSUE_REFUSED if refused else ISSUE_NOT_RESPONDING)
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="read_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        if self.failures:
            self.failures = 0
            self._set_issue(None)
        if not self._identified:
            await self._async_identify()
        self._check_counters(data)
        return data
