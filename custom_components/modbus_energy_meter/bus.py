"""Meter access on a Modbus line shared with every other device on the same port."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any

from pymodbus.client import AsyncModbusSerialClient, AsyncModbusTcpClient
from pymodbus.framer import FramerType

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BAUDRATE,
    CONF_PARITY,
    CONF_SERIAL_PORT,
    CONF_TRANSPORT,
    DOMAIN,
    TRANSPORT_RTU_TCP,
    TRANSPORT_SERIAL,
)
from .modbus_line import ModbusLine, acquire_line, release_line

_LOGGER = logging.getLogger(__name__)

# Idle time between two requests on the line.
_MIN_GAP = 0.02


class BusError(Exception):
    """Communication failure: no connection or no answer."""


class BusResponseError(BusError):
    """The meter answered with a Modbus exception (wrong address or model)."""


def _make_client(data: Mapping[str, Any]) -> AsyncModbusSerialClient | AsyncModbusTcpClient:
    """Retries are disabled: the coordinator simply reads again at the next cycle."""
    if data[CONF_TRANSPORT] == TRANSPORT_SERIAL:
        return AsyncModbusSerialClient(
            port=data[CONF_SERIAL_PORT], baudrate=data[CONF_BAUDRATE],
            bytesize=8, parity=data.get(CONF_PARITY, "N"), stopbits=1, timeout=1, retries=0,
        )
    kwargs: dict[str, Any] = {
        "host": data[CONF_HOST], "port": data[CONF_PORT], "timeout": 1, "retries": 0,
    }
    if data[CONF_TRANSPORT] == TRANSPORT_RTU_TCP:
        kwargs["framer"] = FramerType.RTU
    return AsyncModbusTcpClient(**kwargs)


class ModbusBus:
    """Requests to one meter; the shared line serializes them with other devices."""

    def __init__(self, line: ModbusLine) -> None:
        self.line = line

    @classmethod
    def standalone(cls, data: Mapping[str, Any]) -> ModbusBus:
        """A bus that is not shared, for the connection test of the config flow."""
        return cls(ModbusLine(lambda: _make_client(data)))

    async def read_registers(self, slave: int, address: int, count: int) -> list[int]:
        """Read `count` holding registers with FC03."""
        loop = asyncio.get_running_loop()
        line = self.line
        async with line.lock:
            try:
                if line.last_end is not None:
                    delay = _MIN_GAP - (loop.time() - line.last_end)
                    if delay > 0:
                        await asyncio.sleep(delay)
                client = line.get_client()
                if not client.connected and not await client.connect():
                    raise BusError("Could not connect")
                response = await client.read_holding_registers(address, count=count, device_id=slave)
                if response is None:
                    raise BusError("no response")
            except asyncio.CancelledError:
                line.discard()
                raise
            except Exception as err:
                line.discard()
                raise BusError(f"read at {address:#06x}: {err}") from err
            finally:
                line.last_end = loop.time()
        if response.isError():
            raise BusResponseError(f"read at {address:#06x}: {response}")
        registers: list[int] = list(response.registers)
        if len(registers) < count:
            raise BusResponseError(f"read at {address:#06x}: short response")
        return registers[:count]

    def close(self) -> None:
        self.line.discard()


def acquire_bus(hass: HomeAssistant, data: Mapping[str, Any]) -> ModbusBus:
    return ModbusBus(acquire_line(hass, DOMAIN, data, lambda: _make_client(data)))


def release_bus(hass: HomeAssistant, data: Mapping[str, Any]) -> None:
    release_line(hass, DOMAIN, data)
