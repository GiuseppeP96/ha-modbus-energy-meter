"""Supported meters, as data: the values a meter offers and how to decode them.

Adding a meter with a known register map means adding one MeterModel:

* `values`: every value the meter offers (address, encoding, scale, unit...).
  Values that few installations need set `enabled=False`: their sensor exists
  but is disabled, and its registers are not read until the user enables it.
* `profiles`: when a meter can count energy in alternative ways (for example
  import and export, or a single total), each value names the profiles it
  belongs to; the user picks one profile during setup.
* `ranges`: the documented register ranges. Reads are planned automatically
  from the enabled values and never cross a range, so undocumented addresses
  are never requested.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
import math
import struct
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfReactivePower,
)

PROFILE_IMPORT_EXPORT = "import_export"
PROFILE_TOTAL = "total"


class Encoding(StrEnum):
    FLOAT32 = "float32"  # IEEE 754, high word first (ABCD)
    UINT32 = "uint32"  # high word first
    INT32 = "int32"  # high word first, two's complement


@dataclass(frozen=True)
class Block:
    """Holding registers read with one FC03 request."""

    address: int
    count: int


@dataclass(frozen=True)
class MeterValue:
    key: str  # translation key and unique id suffix
    address: int  # first of the two registers
    encoding: Encoding
    scale: float = 1.0
    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
    diagnostic: bool = False
    enabled: bool = True  # enabled by default
    profiles: frozenset[str] | None = None  # None: in every profile
    absolute: bool = False  # the meter may report the value with a sign
    invalid: int | None = None  # raw value meaning "not available"
    precision: int | None = None


@dataclass(frozen=True)
class MeterModel:
    key: str
    name: str
    manufacturer: str
    values: tuple[MeterValue, ...]
    ranges: tuple[range, ...]
    default_baudrate: int
    default_parity: str
    max_registers: int = 40  # per request
    max_gap: int = 16  # unread registers accepted inside one request
    profiles: tuple[str, ...] = ()  # empty: a single way of counting
    serial_register: int | None = None  # 2 registers, shown as hex
    firmware_register: int | None = None  # 2 registers, FLOAT32

    def values_for(self, profile: str | None) -> tuple[MeterValue, ...]:
        """Values that exist for the chosen profile."""
        return tuple(
            value for value in self.values
            if value.profiles is None or profile in value.profiles
        )


def plan_blocks(model: MeterModel, values: Iterable[MeterValue]) -> tuple[Block, ...]:
    """Fewest requests that cover `values` within the documented ranges."""
    blocks: list[Block] = []
    for documented in model.ranges:
        addresses = sorted({v.address for v in values if v.address in documented})
        start: int | None = None
        end = 0
        for address in addresses:
            if start is not None and (
                address - end <= model.max_gap and address + 2 - start <= model.max_registers
            ):
                end = address + 2
                continue
            if start is not None:
                blocks.append(Block(start, end - start))
            start, end = address, address + 2
        if start is not None:
            blocks.append(Block(start, end - start))
    return tuple(blocks)


# --- value builders ---------------------------------------------------------------

def _energy(key: str, address: int, encoding: Encoding, scale: float = 1.0, *,
            profiles: frozenset[str] | None = None, absolute: bool = False) -> MeterValue:
    return MeterValue(
        key, address, encoding, scale, UnitOfEnergy.KILO_WATT_HOUR,
        SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING,
        profiles=profiles, absolute=absolute, precision=2,
    )


def _power(key: str, address: int, encoding: Encoding, scale: float = 1.0, *,
           enabled: bool = True) -> MeterValue:
    return MeterValue(
        key, address, encoding, scale, UnitOfPower.KILO_WATT, SensorDeviceClass.POWER,
        enabled=enabled, precision=3,
    )


def _measure(key: str, address: int, encoding: Encoding, scale: float, unit: str,
             device_class: SensorDeviceClass, precision: int, *,
             enabled: bool = False, diagnostic: bool = False) -> MeterValue:
    """A secondary measurement: disabled until the user enables it, unless stated."""
    return MeterValue(
        key, address, encoding, scale, unit, device_class,
        diagnostic=diagnostic, enabled=enabled, precision=precision,
    )


def _power_factor(key: str, address: int, encoding: Encoding, scale: float = 1.0, *,
                  enabled: bool = True, invalid: int | None = None) -> MeterValue:
    return MeterValue(
        key, address, encoding, scale, None, SensorDeviceClass.POWER_FACTOR,
        diagnostic=True, enabled=enabled, invalid=invalid, precision=3,
    )


def _phases(make: Callable[..., MeterValue], base_key: str, addresses: tuple[int, int, int],
            encoding: Encoding, scale: float, **kwargs: Any) -> tuple[MeterValue, ...]:
    """The same value for L1, L2 and L3."""
    return tuple(
        make(f"{base_key}_l{phase}", address, encoding, scale, **kwargs)
        for phase, address in enumerate(addresses, start=1)
    )


F, U, S = Encoding.FLOAT32, Encoding.UINT32, Encoding.INT32
V, A, HZ = UnitOfElectricPotential.VOLT, UnitOfElectricCurrent.AMPERE, UnitOfFrequency.HERTZ
BOTH = frozenset({PROFILE_IMPORT_EXPORT})
TOTAL = frozenset({PROFILE_TOTAL})

MODELS: dict[str, MeterModel] = {
    model.key: model
    for model in (
        # Inepro PRO380-Mod (direct and CT): user manual V2.185, appendix 3.
        # Powers are in kW, kvar and kVA.
        MeterModel(
            "pro380", "PRO380-Mod", "Inepro Metering",
            values=(
                _energy("energy_import", 0x600C, F, profiles=BOTH),
                # Shown with a minus sign for most combination codes (manual 7.11).
                _energy("energy_export", 0x6018, F, profiles=BOTH, absolute=True),
                _energy("energy_active", 0x6000, F, profiles=TOTAL),
                _power("active_power", 0x5012, F),
                *_phases(_power_factor, "power_factor", (0x502C, 0x502E, 0x5030), F, 1.0),
                *_phases(_power, "active_power", (0x5014, 0x5016, 0x5018), F, 1.0, enabled=False),
                *_phases(_measure, "voltage", (0x5002, 0x5004, 0x5006), F, 1.0,
                         unit=V, device_class=SensorDeviceClass.VOLTAGE, precision=1),
                *_phases(_measure, "current", (0x500C, 0x500E, 0x5010), F, 1.0,
                         unit=A, device_class=SensorDeviceClass.CURRENT, precision=2,
                         enabled=True, diagnostic=True),
                _measure("frequency", 0x5008, F, 1.0, HZ, SensorDeviceClass.FREQUENCY, 2),
                _measure("reactive_power", 0x501A, F, 1.0, UnitOfReactivePower.KILO_VOLT_AMPERE_REACTIVE,
                         SensorDeviceClass.REACTIVE_POWER, 3),
                _measure("apparent_power", 0x5022, F, 1.0, UnitOfApparentPower.KILO_VOLT_AMPERE,
                         SensorDeviceClass.APPARENT_POWER, 3),
            ),
            ranges=(range(0x5000, 0x5032), range(0x6000, 0x604B)),
            max_gap=24,  # power (0x5012) and power factors (0x502C) in one request
            profiles=(PROFILE_IMPORT_EXPORT, PROFILE_TOTAL),
            default_baudrate=9600, default_parity="E",
            serial_register=0x4000, firmware_register=0x4007,
        ),
        # ABB DMTME: M2M/DMTME communication protocol V2.1, energy in units of
        # 100 Wh (confirmed in the field), powers in W, var and VA (shown in kW,
        # kvar and kVA). Powers are unsigned on the DMTME
        # (signed only on the M2M); a power factor of 2000 means "not available".
        MeterModel(
            "dmtme", "DMTME", "ABB",
            values=(
                _energy("energy_active", 0x103E, U, 0.1),
                _power("active_power", 0x102E, U, 0.001),
                *_phases(_power_factor, "power_factor", (0x1018, 0x101A, 0x101C), S, 0.001,
                         enabled=False, invalid=2000),
                *_phases(_power, "active_power", (0x1030, 0x1032, 0x1034), U, 0.001, enabled=False),
                *_phases(_measure, "voltage", (0x1002, 0x1004, 0x1006), U, 1.0,
                         unit=V, device_class=SensorDeviceClass.VOLTAGE, precision=0),
                *_phases(_measure, "current", (0x1010, 0x1012, 0x1014), U, 0.001,
                         unit=A, device_class=SensorDeviceClass.CURRENT, precision=2,
                         diagnostic=True),
                _measure("frequency", 0x1046, U, 0.001, HZ, SensorDeviceClass.FREQUENCY, 2),
                _measure("reactive_power", 0x1036, U, 0.001, UnitOfReactivePower.KILO_VOLT_AMPERE_REACTIVE,
                         SensorDeviceClass.REACTIVE_POWER, 3),
                _measure("apparent_power", 0x1026, U, 0.001, UnitOfApparentPower.KILO_VOLT_AMPERE,
                         SensorDeviceClass.APPARENT_POWER, 3),
            ),
            # 1042h-1045h are not in the map: the frequency is read on its own.
            ranges=(range(0x1000, 0x1042), range(0x1046, 0x1048)),
            max_registers=48,  # "up to 24 consecutive measures"
            default_baudrate=9600, default_parity="N",
        ),
    )
}


def decode(words: tuple[int, int], encoding: Encoding) -> float:
    raw = (words[0] << 16) | words[1]
    if encoding is Encoding.FLOAT32:
        return float(struct.unpack(">f", raw.to_bytes(4, "big"))[0])
    if encoding is Encoding.INT32 and raw >= 0x80000000:
        return float(raw - 0x100000000)
    return float(raw)


def read_value(value: MeterValue, registers: dict[int, int]) -> float | None:
    """Value in its unit, or None when not available or not a number."""
    words = (registers[value.address], registers[value.address + 1])
    if value.invalid is not None and ((words[0] << 16) | words[1]) == value.invalid:
        return None
    result = decode(words, value.encoding)
    if not math.isfinite(result):
        return None
    result *= value.scale
    return abs(result) if value.absolute else result
