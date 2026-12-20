"""Integration constants."""

DOMAIN = "modbus_energy_meter"

CONF_MODEL = "model"
CONF_SLAVE = "slave"
CONF_TRANSPORT = "transport"
CONF_SERIAL_PORT = "serial_port"
CONF_BAUDRATE = "baudrate"
CONF_PARITY = "parity"
CONF_PROFILE = "profile"

TRANSPORT_SERIAL = "serial"
TRANSPORT_TCP = "tcp"
TRANSPORT_RTU_TCP = "rtu_tcp"
TRANSPORTS = (TRANSPORT_SERIAL, TRANSPORT_TCP, TRANSPORT_RTU_TCP)

BAUDRATES = (1200, 2400, 4800, 9600, 19200)
PARITIES = ("N", "E", "O")
DEFAULT_PORT = 502

OPT_INTERVAL = "interval"
DEFAULT_INTERVAL = 10

FAILURES_BEFORE_ISSUE = 5
ISSUE_NOT_RESPONDING = "not_responding"
ISSUE_REFUSED = "read_refused"
