"""Config, reconfigure and options flows."""
from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.modbus_energy_meter.const import DOMAIN

from .conftest import DATA, MQTT_OPTIONS, TCP, Broker, FakeModbus, make_entry, settle

DEVICE = {"name": "Meter", "model": "pro380", "slave": 3, "transport": "tcp"}


async def _to_connection(hass: HomeAssistant, device: dict[str, Any] = DEVICE,
                         profile: str = "import_export") -> Any:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], device)
    if result["step_id"] == "profile":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"profile": profile})
    assert result["step_id"] == "connection"
    return result


async def test_user_flow_tcp_with_errors_then_success(hass: HomeAssistant, modbus: FakeModbus) -> None:
    result = await _to_connection(hass)
    modbus.mode = "down"
    retry = await hass.config_entries.flow.async_configure(result["flow_id"], TCP)
    assert retry["errors"] == {"base": "cannot_connect"}
    modbus.mode = "refuse"
    retry = await hass.config_entries.flow.async_configure(result["flow_id"], TCP)
    assert retry["errors"] == {"base": "wrong_device"}
    modbus.mode = "ok"
    done = await hass.config_entries.flow.async_configure(result["flow_id"], TCP)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"] == {**DEVICE, "profile": "import_export", **TCP}
    assert done["result"].unique_id == "tcp:192.0.2.1:502:3"
    await hass.async_block_till_done()
    assert (0x500C, 38) in modbus.calls and (0x600C, 0x0E) in modbus.calls


async def test_user_flow_serial(hass: HomeAssistant, modbus: FakeModbus) -> None:
    result = await _to_connection(hass, {**DEVICE, "transport": "serial", "model": "dmtme"})
    form = result["data_schema"].schema
    defaults = {str(key): key.default() for key in form}
    assert defaults["parity"] == "N" and defaults["baudrate"] == 9600
    done = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"serial_port": "/dev/ttyUSB0", "baudrate": 9600, "parity": "E"}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["result"].unique_id == "serial:/dev/ttyUSB0:3"
    assert done["data"]["parity"] == "E"
    assert (0x102E, 0x12) in modbus.calls


async def test_duplicate_is_aborted(hass: HomeAssistant, modbus: FakeModbus) -> None:
    make_entry(hass)
    result = await _to_connection(hass)
    abort = await hass.config_entries.flow.async_configure(result["flow_id"], TCP)
    assert abort["type"] is FlowResultType.ABORT
    assert abort["reason"] == "already_configured"


async def test_reconfigure_same_and_other_transport(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DEVICE, "slave": 4})
    assert result["step_id"] == "profile"
    # The stored profile is proposed again.
    assert next(iter(result["data_schema"].schema)).default() == "import_export"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"profile": "total"})
    assert result["step_id"] == "connection"
    done = await hass.config_entries.flow.async_configure(result["flow_id"], TCP)
    assert done["reason"] == "reconfigure_successful"
    assert entry.data["slave"] == 4 and entry.unique_id == "tcp:192.0.2.1:502:4"
    assert entry.data["profile"] == "total"

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DEVICE, "transport": "rtu_tcp"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"profile": "total"})
    modbus.mode = "down"
    retry = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "192.0.2.9", "port": 4196})
    assert retry["errors"] == {"base": "cannot_connect"}


async def test_reconfigure_to_existing_address_aborts(hass: HomeAssistant, modbus: FakeModbus) -> None:
    make_entry(hass, slave=5)
    entry = make_entry(hass, slave=3)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**DEVICE, "slave": 5})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"profile": "import_export"})
    abort = await hass.config_entries.flow.async_configure(result["flow_id"], TCP)
    assert abort["reason"] == "already_configured"


async def _options(hass: HomeAssistant, entry: Any, step: str) -> Any:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": step})


async def test_polling_option_keeps_mqtt_settings(hass: HomeAssistant, modbus: FakeModbus, broker: Broker) -> None:
    entry = make_entry(hass, options=MQTT_OPTIONS)
    await hass.config_entries.async_setup(entry.entry_id)
    result = await _options(hass, entry, "polling")
    done = await hass.config_entries.options.async_configure(result["flow_id"], {"interval": 2})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert entry.options == {**MQTT_OPTIONS, "interval": 2}
    assert entry.runtime_data.update_interval.total_seconds() == 2


async def test_mqtt_option_errors(hass: HomeAssistant, modbus: FakeModbus, broker: Broker, tmp_path: Any) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    result = await _options(hass, entry, "mqtt")
    assert result["step_id"] == "mqtt"
    bogus = tmp_path / "bogus.pem"
    bogus.write_text("not a certificate")
    cases = [
        ({"mqtt_enabled": True, "mqtt_host": ""}, "mqtt_host_required"),
        ({"mqtt_enabled": True, "mqtt_host": "b", "mqtt_ca": "/missing.crt"}, "mqtt_file_not_found"),
        ({"mqtt_enabled": True, "mqtt_host": "b", "mqtt_ca": "", "mqtt_cert": str(bogus)}, "mqtt_cert_and_key"),
        ({"mqtt_enabled": True, "mqtt_host": "b", "mqtt_ca": str(bogus), "mqtt_cert": ""}, "mqtt_tls_error"),
    ]
    for user_input, error in cases:
        retry = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
        assert retry["errors"] == {"base": error}, user_input
    broker.refuse = True
    retry = await hass.config_entries.options.async_configure(result["flow_id"], {"mqtt_enabled": True, "mqtt_host": "b", "mqtt_ca": ""})
    assert retry["errors"] == {"base": "mqtt_refused"}
    broker.refuse, broker.down = False, True
    retry = await hass.config_entries.options.async_configure(result["flow_id"], {"mqtt_enabled": True, "mqtt_host": "b"})
    assert retry["errors"] == {"base": "mqtt_cannot_connect"}
    broker.down = False
    done = await hass.config_entries.options.async_configure(
        result["flow_id"], {"mqtt_enabled": True, "mqtt_host": "b", "mqtt_username": "u", "mqtt_password": "p"}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert broker.last.kwargs["username"] == "u" and broker.last.hostname == "b" and broker.last.port == 8883
    assert entry.options["mqtt_host"] == "b"


async def test_disabling_mqtt_removes_remote_entities(hass: HomeAssistant, modbus: FakeModbus, broker: Broker) -> None:
    entry = make_entry(hass, options=MQTT_OPTIONS)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert len(broker.config("/sensor/")) == 3  # power factors and currents are diagnostics: not published
    result = await _options(hass, entry, "mqtt")
    done = await hass.config_entries.options.async_configure(result["flow_id"], {**MQTT_OPTIONS, "mqtt_enabled": False})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    assert broker.retained == {}


async def test_withdraw_when_broker_is_down_keeps_topics(hass: HomeAssistant, modbus: FakeModbus, broker: Broker) -> None:
    entry = make_entry(hass, options=MQTT_OPTIONS)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    result = await _options(hass, entry, "mqtt")
    broker.down = True
    with patch("custom_components.modbus_energy_meter.cloud_mqtt.async_validate_mqtt", return_value=None):
        await hass.config_entries.options.async_configure(result["flow_id"], {**MQTT_OPTIONS, "mqtt_enabled": False})
    await settle(hass)
    assert broker.config("/sensor/")


async def test_data_has_no_mqtt_settings(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    assert set(entry.data) == set(DATA)
