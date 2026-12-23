"""Fixtures: a fake Modbus client and a fake MQTT broker, against a real Home Assistant core."""
from __future__ import annotations

import asyncio
import struct
from collections.abc import Generator
import pathlib
import sys
from typing import Any
from unittest.mock import patch

import aiomqtt
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.modbus_energy_meter import cloud_mqtt  # noqa: E402
from custom_components.modbus_energy_meter.const import DOMAIN  # noqa: E402

pytest_plugins = "pytest_homeassistant_custom_component"

TCP = {"host": "192.0.2.1", "port": 502}
DATA = {"name": "Meter", "model": "pro380", "slave": 3, "transport": "tcp", **TCP}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> Generator[None]:
    yield


class Response:
    def __init__(self, registers: list[int] | None = None, error: bool = False) -> None:
        self.registers = registers or []
        self._error = error

    def isError(self) -> bool:
        return self._error


def float_words(value: float) -> list[int]:
    raw = int.from_bytes(struct.pack(">f", value), "big")
    return [raw >> 16, raw & 0xFFFF]


def u32_words(value: int) -> list[int]:
    return [(value >> 16) & 0xFFFF, value & 0xFFFF]


class FakeModbus:
    """Holding registers of a PRO380 and a DMTME; `mode` selects a failure."""

    def __init__(self) -> None:
        self.memory: dict[int, int] = {}
        self.set_float(0x600C, 1234.5)  # import kWh
        self.set_float(0x6018, -56.25)  # export kWh, negative as on most combination codes
        self.set_float(0x5012, -1.5)  # total active power kW (exporting)
        self.set_float(0x502C, 0.98)
        self.set_float(0x502E, 0.95)
        self.set_float(0x5030, -0.5)
        self.memory.update({0x4000: 0x1234, 0x4001: 0xABCD})
        self.set_float(0x4007, 1.18)
        self.set_float(0x5002, 231.5)  # voltage L1
        self.set_float(0x5008, 50.01)  # frequency
        self.memory.update({0x1002: 0, 0x1003: 229, 0x1046: 0, 0x1047: 49980})  # DMTME V L1, mHz
        self.set_float(0x6000, 987.25)  # total active energy kWh (sub-meter)
        self.set_u32(0x103E, 123456)  # units of 100 Wh: 12345.6 kWh
        self.set_u32(0x102E, 2300)  # W
        self.memory.update({0x1018: 0, 0x1019: 2000})  # DMTME PF L1 "not available"
        self.mode = "ok"  # ok | refuse | down | raise | none | short
        self.refuse_identity = False
        self._connected = False
        self.calls: list[tuple[int, int]] = []
        self.closed = 0

    def set_float(self, address: int, value: float) -> None:
        self.memory[address], self.memory[address + 1] = float_words(value)

    def set_u32(self, address: int, value: int) -> None:
        self.memory[address], self.memory[address + 1] = u32_words(value)

    @property
    def connected(self) -> bool:
        return self._connected and self.mode != "down"

    async def connect(self) -> bool:
        if self.mode == "down":
            return False
        self._connected = True
        return True

    def close(self) -> None:
        self._connected = False
        self.closed += 1

    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Response | None:
        self.calls.append((address, count))
        if self.mode == "raise":
            raise OSError("line broken")
        if self.mode == "none":
            return None
        if self.mode == "refuse" or (self.refuse_identity and address in (0x4000, 0x4007)):
            return Response(error=True)
        words = [self.memory.get(address + i, 0) for i in range(count)]
        return Response(words[:-1] if self.mode == "short" else words)


@pytest.fixture
def modbus() -> Generator[FakeModbus]:
    fake = FakeModbus()
    with (
        patch("custom_components.modbus_energy_meter.bus.AsyncModbusTcpClient", return_value=fake),
        patch("custom_components.modbus_energy_meter.bus.AsyncModbusSerialClient", return_value=fake),
    ):
        yield fake


class FakeTopic:
    def __init__(self, value: str) -> None:
        self.value = value


class FakeMessage:
    def __init__(self, topic: str, payload: Any, retain: bool) -> None:
        self.topic = FakeTopic(topic)
        self.payload = payload
        self.retain = retain


class Broker:
    """Shared state of the fake broker."""

    def __init__(self) -> None:
        self.retained: dict[str, Any] = {}
        self.published: list[tuple[str, Any, bool]] = []
        self.subscriptions: list[str] = []
        self.clients: list[FakeMqttClient] = []
        self.refuse = False
        self.down = False
        self.fail_publishes = 0  # acknowledgements that do not arrive in time

    @property
    def last(self) -> FakeMqttClient:
        return self.clients[-1]

    def config(self, topic_part: str) -> list[str]:
        return [t for t in self.retained if t.endswith("/config") and topic_part in t]

    async def send(self, topic: str, payload: Any, retain: bool = False) -> None:
        await self.last.incoming.put(FakeMessage(topic, payload, retain))


class FakeMqttClient:
    broker: Broker

    def __init__(self, hostname: str, port: int, **kwargs: Any) -> None:
        self.hostname, self.port, self.kwargs = hostname, port, kwargs
        self.incoming: asyncio.Queue[FakeMessage | None] = asyncio.Queue()
        self.open = False
        self.broker.clients.append(self)

    async def __aenter__(self) -> FakeMqttClient:
        if self.broker.refuse:
            raise aiomqtt.MqttCodeError(5, "not authorized")
        if self.broker.down:
            raise aiomqtt.MqttError("connection refused")
        self.open = True
        return self

    async def __aexit__(self, *args: Any) -> None:
        self.open = False

    async def publish(self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False,
                      timeout: float | None = None) -> None:
        if not self.open:
            raise aiomqtt.MqttError("not connected")
        if self.broker.fail_publishes:
            self.broker.fail_publishes -= 1
            raise aiomqtt.MqttError("Operation timed out")
        self.broker.published.append((topic, payload, retain))
        if retain:
            if payload in (b"", ""):
                self.broker.retained.pop(topic, None)
            else:
                self.broker.retained[topic] = payload

    async def subscribe(self, topic: str, qos: int = 0) -> None:
        self.broker.subscriptions.append(topic)

    def drop(self) -> None:
        """Simulate a lost connection."""
        self.incoming.put_nowait(None)

    @property
    def messages(self) -> FakeMqttClient:
        return self

    def __aiter__(self) -> FakeMqttClient:
        return self

    async def __anext__(self) -> FakeMessage:
        message = await self.incoming.get()
        if message is None:
            raise aiomqtt.MqttError("connection lost")
        return message


@pytest.fixture
def broker() -> Generator[Broker]:
    state = Broker()
    client = type("BoundFakeMqttClient", (FakeMqttClient,), {"broker": state})
    with (
        patch.object(cloud_mqtt.aiomqtt, "Client", client),
        patch.object(cloud_mqtt, "RECONNECT_DELAY", (0.01, 0.02)),
    ):
        yield state


MQTT_OPTIONS = {"mqtt_enabled": True, "mqtt_host": "broker.example"}


def make_entry(hass: Any, options: dict[str, Any] | None = None, **data: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title=data.get("name", "Meter"), unique_id=f"tcp:192.0.2.1:502:{data.get('slave', 3)}",
        data={**DATA, **data}, options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


async def settle(hass: Any) -> None:
    """Let the MQTT background tasks run."""
    for _ in range(5):
        await asyncio.sleep(0)
        await hass.async_block_till_done()
