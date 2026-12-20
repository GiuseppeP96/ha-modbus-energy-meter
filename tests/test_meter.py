"""Setup, values, counter guard, repair issues, diagnostics, bus."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.modbus_energy_meter import bus as bus_module
from custom_components.modbus_energy_meter.bus import BusError, BusResponseError, ModbusBus
from custom_components.modbus_energy_meter.const import DOMAIN
from custom_components.modbus_energy_meter.modbus_line import REGISTRY_KEY
from custom_components.modbus_energy_meter.models import MODELS, Block, Encoding, decode, plan_blocks, read_value

from .conftest import FakeModbus, float_words, make_entry

IMPORT = "sensor.meter_energy_imported"
EXPORT = "sensor.meter_energy_exported"
POWER = "sensor.meter_active_power"


def test_decoding() -> None:
    assert decode((0x4049, 0x0FDB), Encoding.FLOAT32) == pytest.approx(3.14159, abs=1e-5)
    assert decode((0xFFFF, 0xFFF9), Encoding.INT32) == -7
    assert decode((0xFFFF, 0xFFF9), Encoding.UINT32) == 0xFFFFFFF9
    pro = MODELS["pro380"]
    pf = next(v for v in pro.values if v.key == "power_factor_l1")
    nan = float_words(float("nan"))
    assert read_value(pf, {0x502C: nan[0], 0x502D: nan[1]}) is None
    invalid = pf.__class__(**{**pf.__dict__, "invalid": 2000})
    assert read_value(invalid, {0x502C: 0, 0x502D: 2000}) is None


async def test_pro380_values(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert float(hass.states.get(IMPORT).state) == pytest.approx(1234.5)
    assert float(hass.states.get(EXPORT).state) == pytest.approx(56.25)  # sign removed
    assert float(hass.states.get(POWER).state) == pytest.approx(-1.5)  # kW, negative = exporting
    assert hass.states.get(POWER).attributes["unit_of_measurement"] == "kW"
    assert hass.states.get(IMPORT).attributes["state_class"] == "total_increasing"
    assert hass.states.get(IMPORT).attributes["unit_of_measurement"] == "kWh"
    assert float(hass.states.get("sensor.meter_power_factor_l3").state) == pytest.approx(-0.5)
    pf = er.async_get(hass).async_get("sensor.meter_power_factor_l1")
    assert pf.entity_category is EntityCategory.DIAGNOSTIC
    assert sorted(set(modbus.calls))[2:] == [(0x500C, 38), (0x600C, 0x0E)]
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    assert device.serial_number == "1234ABCD" and device.sw_version == "1.18"
    assert device.manufacturer == "Inepro Metering"


async def test_dmtme_values(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass, model="dmtme", name="ABB")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.abb_active_energy").state) == pytest.approx(12345.6)
    assert float(hass.states.get("sensor.abb_active_power").state) == pytest.approx(2.3)
    assert hass.states.get("sensor.abb_active_power").attributes["unit_of_measurement"] == "kW"
    assert len(hass.states.async_all("sensor")) == 2  # everything else is disabled
    assert modbus.calls[0] == (0x102E, 0x12)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    assert device.serial_number is None and device.manufacturer == "ABB"


async def test_pro380_total_profile(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass, name="Sub", profile="total")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    enabled = {s.entity_id for s in hass.states.async_all("sensor")}
    assert enabled == {
        "sensor.sub_active_energy", "sensor.sub_active_power",
        "sensor.sub_power_factor_l1", "sensor.sub_power_factor_l2", "sensor.sub_power_factor_l3",
        "sensor.sub_current_l1", "sensor.sub_current_l2", "sensor.sub_current_l3",
    }
    assert float(hass.states.get("sensor.sub_active_energy").state) == pytest.approx(987.25)
    assert sorted(set(modbus.calls) - {(0x4000, 2), (0x4007, 2)}) == [(0x500C, 38), (0x6000, 0x02)]


async def test_currents_are_enabled_diagnostics(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.set_float(0x500C, 12.5)
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    reg = er.async_get(hass).async_get("sensor.meter_current_l1")
    assert reg.entity_category is EntityCategory.DIAGNOSTIC and reg.disabled_by is None
    assert float(hass.states.get("sensor.meter_current_l1").state) == pytest.approx(12.5)
    assert hass.states.get("sensor.meter_current_l1").attributes["unit_of_measurement"] == "A"


async def test_newly_default_sensors_are_enabled_on_upgrade(hass: HomeAssistant, modbus: FakeModbus) -> None:
    """Currents disabled by an earlier version get enabled; a sensor the user disabled does not."""
    entry = make_entry(hass)
    registry = er.async_get(hass)
    for phase, disabler in ((1, er.RegistryEntryDisabler.INTEGRATION), (2, er.RegistryEntryDisabler.USER)):
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_current_l{phase}", config_entry=entry,
            suggested_object_id=f"meter_current_l{phase}", disabled_by=disabler,
        )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get("sensor.meter_current_l1").disabled_by is None
    assert registry.async_get("sensor.meter_current_l2").disabled_by is er.RegistryEntryDisabler.USER
    assert hass.states.get("sensor.meter_current_l1") is not None


async def test_secondary_values_are_disabled_and_not_read(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    voltage = registry.async_get("sensor.meter_voltage_l1")
    assert voltage.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 18
    assert sorted(set(modbus.calls)) == [(0x4000, 2), (0x4007, 2), (0x500C, 38), (0x600C, 0x0E)]

    registry.async_update_entity(voltage.entity_id, disabled_by=None)
    registry.async_update_entity("sensor.meter_frequency", disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.meter_voltage_l1").state) == pytest.approx(231.5)
    assert float(hass.states.get("sensor.meter_frequency").state) == pytest.approx(50.01)
    # Voltage..power factors span 48 registers: two requests within the 40-register limit.
    assert (0x5002, 18) in modbus.calls and (0x502C, 6) in modbus.calls


async def test_changing_profile_removes_old_sensors(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    registry = er.async_get(hass)
    assert registry.async_get("sensor.meter_energy_imported") is not None
    hass.config_entries.async_update_entry(entry, data={**entry.data, "profile": "total"})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get("sensor.meter_energy_imported") is None
    assert registry.async_get("sensor.meter_energy_exported") is None
    assert hass.states.get("sensor.meter_active_energy") is not None
    # An unknown stored profile falls back to the first one of the model.
    hass.config_entries.async_update_entry(entry, data={**entry.data, "profile": "bogus"})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.meter_energy_imported") is not None


def test_block_planning() -> None:
    pro = MODELS["pro380"]
    every = pro.values_for("import_export")
    blocks = plan_blocks(pro, every)
    assert all(any(b.address >= r.start and b.address + b.count <= r.stop for r in pro.ranges) for b in blocks)
    assert all(b.count <= pro.max_registers for b in blocks)
    covered = {a for b in blocks for a in range(b.address, b.address + b.count)}
    assert all({v.address, v.address + 1} <= covered for v in every)
    dmtme = MODELS["dmtme"]
    assert plan_blocks(dmtme, [v for v in dmtme.values if v.key in ("energy_active", "frequency")]) == (
        Block(0x103E, 2), Block(0x1046, 2),  # never across the undocumented 1042h-1045h
    )


async def test_dmtme_secondary_values(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass, model="dmtme", name="ABB")
    await hass.config_entries.async_setup(entry.entry_id)
    registry = er.async_get(hass)
    for entity_id in ("sensor.abb_voltage_l1", "sensor.abb_frequency", "sensor.abb_power_factor_l1"):
        registry.async_update_entity(entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.abb_voltage_l1").state) == 229
    assert float(hass.states.get("sensor.abb_frequency").state) == pytest.approx(49.98)
    assert hass.states.get("sensor.abb_power_factor_l1").state == "unavailable"  # 2000 = no current


async def test_identity_failure_is_not_an_error(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.refuse_identity = True
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.serial_number is None


async def test_counter_never_goes_back(hass: HomeAssistant, modbus: FakeModbus, caplog: pytest.LogCaptureFixture) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    modbus.set_float(0x600C, 0.0)  # a bad reading
    await coordinator.async_refresh()
    assert float(hass.states.get(IMPORT).state) == pytest.approx(1234.5)
    assert "went back" in caplog.text
    modbus.set_float(0x600C, 1240.0)
    await coordinator.async_refresh()
    assert float(hass.states.get(IMPORT).state) == pytest.approx(1240.0)
    # A real reset (meter replaced) repeats: accepted at the third reading.
    modbus.set_float(0x600C, 2.0)
    for _ in range(2):
        await coordinator.async_refresh()
        assert float(hass.states.get(IMPORT).state) == pytest.approx(1240.0)
    await coordinator.async_refresh()
    assert float(hass.states.get(IMPORT).state) == pytest.approx(2.0)
    assert "reset from" in caplog.text
    # A counter that becomes unreadable keeps its last value.
    nan = float_words(float("nan"))
    modbus.memory[0x600C], modbus.memory[0x600D] = nan
    await coordinator.async_refresh()
    assert float(hass.states.get(IMPORT).state) == pytest.approx(2.0)
    # A power factor that is not a number makes only that sensor unavailable.
    modbus.memory[0x502C], modbus.memory[0x502D] = nan
    await coordinator.async_refresh()
    assert hass.states.get("sensor.meter_power_factor_l1").state == "unavailable"
    assert hass.states.get(POWER).state != "unavailable"


async def test_setup_retry_and_repair_issues(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.mode = "down"
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.data[REGISTRY_KEY]
    modbus.mode = "ok"
    await hass.config_entries.async_reload(entry.entry_id)
    coordinator = entry.runtime_data
    issues = ir.async_get(hass)
    modbus.mode = "raise"
    for _ in range(5):
        await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"not_responding_{entry.entry_id}") is not None
    assert hass.states.get(POWER).state == "unavailable"
    modbus.mode = "refuse"
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"read_refused_{entry.entry_id}") is not None
    modbus.mode = "ok"
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"read_refused_{entry.entry_id}") is None


async def test_diagnostics_and_unload(hass: HomeAssistant, hass_client, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["entry"]["host"] == "**REDACTED**" and diag["update_interval"] == 10
    assert diag["values"]["energy_import"] == pytest.approx(1234.5)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not hass.data[REGISTRY_KEY] and modbus.closed
    await hass.config_entries.async_remove(entry.entry_id)


async def test_bus(modbus: FakeModbus) -> None:
    bus = ModbusBus.standalone({"transport": "rtu_tcp", "host": "h", "port": 4196})
    assert await bus.read_registers(1, 0x4000, 2) == [0x1234, 0xABCD]
    for mode, error in (("raise", BusError), ("none", BusError), ("down", BusError),
                        ("refuse", BusResponseError), ("short", BusResponseError)):
        modbus.mode = mode
        with pytest.raises(error):
            await bus.read_registers(1, 0x4000, 2)
    bus.close()


async def test_serial_client_uses_the_parity() -> None:
    with patch.object(bus_module, "AsyncModbusSerialClient") as serial:
        bus_module._make_client({"transport": "serial", "serial_port": "/dev/ttyUSB0", "baudrate": 9600, "parity": "E"})
    assert serial.call_args.kwargs["parity"] == "E"
    with patch.object(bus_module, "AsyncModbusTcpClient") as tcp:
        bus_module._make_client({"transport": "rtu_tcp", "host": "h", "port": 1})
    assert "framer" in tcp.call_args.kwargs


async def test_cancelled_request_discards_client(modbus: FakeModbus) -> None:
    started = asyncio.Event()

    async def hang(*args: object, **kwargs: object) -> None:
        started.set()
        await asyncio.Event().wait()

    modbus.read_holding_registers = hang  # type: ignore[method-assign]
    bus = ModbusBus.standalone({"transport": "tcp", "host": "h", "port": 502})
    task = asyncio.create_task(bus.read_registers(1, 0, 2))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus.line.client is None


async def test_line_is_shared_across_integrations(hass: HomeAssistant) -> None:
    from custom_components.modbus_energy_meter.modbus_line import ModbusLine, acquire_line, line_key, release_line

    data = {"transport": "serial", "serial_port": "/dev/ttyUSB0"}
    first = acquire_line(hass, "waveshare_modbus_relay", data, lambda: None)
    second = acquire_line(hass, DOMAIN, {**data, "parity": "E"}, lambda: None)
    assert first is second and first.refs == 2
    release_line(hass, "waveshare_modbus_relay", data)
    release_line(hass, DOMAIN, data)
    assert not hass.data[REGISTRY_KEY]
    release_line(hass, DOMAIN, data)  # unknown: no error
    assert line_key({"transport": "tcp", "host": "H", "port": 5}) == ("tcp", "h", 5)

    class Broken:
        def close(self) -> None:
            raise OSError("boom")

    line = ModbusLine(Broken())
    assert line.get_client() is not None
    line.discard()
    ModbusLine(lambda: None).discard()


def test_apply_timeout() -> None:
    from custom_components.modbus_energy_meter.modbus_line import apply_timeout

    class Params:
        timeout_connect = 1.0

    class Ctx:
        comm_params = Params()

    class Client:
        ctx = Ctx()

    client = Client()
    apply_timeout(client, 3.0)
    assert client.ctx.comm_params.timeout_connect == 3.0
    apply_timeout(object(), 3.0)  # clients without those attributes are left alone
