"""Supported meters: which registers to read and how to decode them.

A model is data only: the blocks read at every cycle and the values taken from
them. Adding a meter with a known map means adding one entry to MODELS.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
import struct

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfPower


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
    state_class: SensorStateClass | None = None
    diagnostic: bool = False
    absolute: bool = False  # the meter may report the value with a sign
    invalid: int | None = None  # raw value meaning "not available"
    precision: int | None = None


@dataclass(frozen=True)
class MeterModel:
    key: str
    name: str
    manufacturer: str
    blocks: tuple[Block, ...]
    values: tuple[MeterValue, ...]
    # Serial settings of a meter fresh from the factory.
    default_baudrate: int
    default_parity: str
    serial_register: int | None = None  # 2 registers, shown as hex
    firmware_register: int | None = None  # 2 registers, FLOAT32


def _energy(key: str, address: int, encoding: Encoding, scale: float = 1.0, *,
            absolute: bool = False) -> MeterValue:
    return MeterValue(
        key, address, encoding, scale, UnitOfEnergy.KILO_WATT_HOUR,
        SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING,
        absolute=absolute, precision=2,
    )


def _power(address: int, encoding: Encoding, scale: float = 1.0) -> MeterValue:
    return MeterValue(
        "active_power", address, encoding, scale, UnitOfPower.WATT,
        SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT, precision=0,
    )


def _power_factor(key: str, address: int, encoding: Encoding, scale: float = 1.0,
                  invalid: int | None = None) -> MeterValue:
    return MeterValue(
        key, address, encoding, scale, None, SensorDeviceClass.POWER_FACTOR,
        SensorStateClass.MEASUREMENT, diagnostic=True, invalid=invalid, precision=3,
    )


MODELS: dict[str, MeterModel] = {
    model.key: model
    for model in (
        # Inepro PRO380-Mod (direct and CT): user manual V2.185, appendix 3.
        MeterModel(
            "pro380", "PRO380-Mod", "Inepro Metering",
            blocks=(Block(0x5012, 0x20), Block(0x600C, 0x0E)),
            values=(
                _energy("energy_import", 0x600C, Encoding.FLOAT32),
                # Shown with a minus sign for most combination codes (manual 7.11).
                _energy("energy_export", 0x6018, Encoding.FLOAT32, absolute=True),
                _power(0x5012, Encoding.FLOAT32, 1000),  # kW
                _power_factor("power_factor_l1", 0x502C, Encoding.FLOAT32),
                _power_factor("power_factor_l2", 0x502E, Encoding.FLOAT32),
                _power_factor("power_factor_l3", 0x5030, Encoding.FLOAT32),
            ),
            default_baudrate=9600, default_parity="E",
            serial_register=0x4000, firmware_register=0x4007,
        ),
        # Inepro PRO380-Mod used as a one-way sub-meter: total active energy (0x6000).
        MeterModel(
            "pro380_import", "PRO380-Mod (import only)", "Inepro Metering",
            blocks=(Block(0x5012, 0x20), Block(0x6000, 0x02)),
            values=(
                _energy("energy_active", 0x6000, Encoding.FLOAT32),
                _power(0x5012, Encoding.FLOAT32, 1000),  # kW
                _power_factor("power_factor_l1", 0x502C, Encoding.FLOAT32),
                _power_factor("power_factor_l2", 0x502E, Encoding.FLOAT32),
                _power_factor("power_factor_l3", 0x5030, Encoding.FLOAT32),
            ),
            default_baudrate=9600, default_parity="E",
            serial_register=0x4000, firmware_register=0x4007,
        ),
        # ABB DMTME: map from the M2M/DMTME communication protocol V2.1. The scales
        # come from installations in the field: energy in units of 100 Wh ("Wh * 100"
        # in the protocol) and active power in mW (the protocol says W). Power is
        # unsigned on the DMTME (signed only on the M2M).
        MeterModel(
            "dmtme", "DMTME", "ABB",
            blocks=(Block(0x102E, 0x12),),
            values=(
                _energy("energy_active", 0x103E, Encoding.UINT32, 0.1),
                _power(0x102E, Encoding.UINT32, 0.001),
            ),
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
