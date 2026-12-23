"""All RackWatch constants: broker, topics, racks, thresholds and timings."""
from pathlib import Path

# --- Broker -----------------------------------------------------------------
BROKER_HOST = "localhost"  # public alternative: "broker.hivemq.com"
BROKER_PORT = 1883
KEEPALIVE_SECS = 30
QOS = 1
CLIENT_ID_PREFIX = "rackwatch"

# --- Racks and devices ------------------------------------------------------
RACKS = ["rack1", "rack2"]
ROOM = "room"  # "rack" name used by devices that serve the whole room

LEAK_ID = "leak_1"
KNOB_ID = "knob_1"
ACK_ID = "ack_1"


def dht_id(rack: str) -> str:
    return f"dht_{rack}"


def power_id(rack: str) -> str:
    return f"pwr_{rack}"


def fan_id(rack: str) -> str:
    return f"fan_{rack}"


# device_id -> (type, rack)
DEVICES: dict[str, tuple[str, str]] = {
    LEAK_ID: ("leak", ROOM),
    KNOB_ID: ("knob", ROOM),
    ACK_ID: ("button", ROOM),
}
for _rack in RACKS:
    DEVICES[dht_id(_rack)] = ("dht", _rack)
    DEVICES[power_id(_rack)] = ("power", _rack)
    DEVICES[fan_id(_rack)] = ("relay", _rack)

# --- Topics -----------------------------------------------------------------
TOPIC_PREFIX = "rackwatch"


def topic_all() -> str:
    return f"{TOPIC_PREFIX}/#"


def topic_env(rack: str) -> str:
    return f"{TOPIC_PREFIX}/sensors/{rack}/env"


def topic_power(rack: str) -> str:
    return f"{TOPIC_PREFIX}/sensors/{rack}/power"


def topic_leak() -> str:
    return f"{TOPIC_PREFIX}/sensors/{ROOM}/leak"


def topic_setpoint(rack: str) -> str:
    return f"{TOPIC_PREFIX}/controls/{rack}/setpoint"


def topic_fan_command(rack: str) -> str:
    return f"{TOPIC_PREFIX}/actuators/{rack}/fan/command"


def topic_fan_status(rack: str) -> str:
    return f"{TOPIC_PREFIX}/actuators/{rack}/fan/status"


def topic_alert(level: str) -> str:
    """Alert topic for a level: INFO, WARNING or ALARM."""
    return f"{TOPIC_PREFIX}/alerts/{level.lower()}"


def topic_ack() -> str:
    return f"{TOPIC_PREFIX}/alerts/ack"


def topic_device_status(device_id: str) -> str:
    return f"{TOPIC_PREFIX}/devices/{device_id}/status"


# --- Emulator behaviour -----------------------------------------------------
SENSOR_INTERVAL = 2.0  # seconds between readings
BASE_TEMP = 22.0  # temperature the Normal mode drifts back to
HEAT_STEP = 0.5  # degrees C per reading in Heat-up mode
COOL_STEP = 0.5  # degrees C per reading in Cool-down mode
FAN_COOL_STEP = 0.4  # degrees C per reading while the fan is ON
NORMAL_MAX_STEP = 0.3  # fastest drift back to BASE_TEMP, per reading
TEMP_NOISE = 0.05
TEMP_MIN, TEMP_MAX = 16.0, 60.0
BASE_HUM = 41.0

POWER_BASE_W = 800  # starting load of the power meter
POWER_MIN_W, POWER_MAX_W = 300, 2000
POWER_NOISE_W = 15

DEFAULT_SETPOINT = 27.0  # used until the knob publishes a value
SETPOINT_MIN, SETPOINT_MAX = 18.0, 35.0
SETPOINT_STEP = 0.5
SETTLE_MS = 300  # a dial or slider publishes after being still this long

# --- Rules ------------------------------------------------------------------
WARNING_MARGIN = 2.0  # temp_warning: above setpoint - 2, until below setpoint - 3
WARNING_CLEAR_MARGIN = 3.0
ALARM_CLEAR_MARGIN = 1.0  # temp_alarm: above setpoint, until below setpoint - 1

RATE_WINDOW_SECS = 60
RATE_LIMIT = 2.0  # degrees C of rise within the window
RATE_CLEAR = 1.0

HUM_LOW, HUM_HIGH = 20.0, 60.0
HUM_CLEAR_LOW, HUM_CLEAR_HIGH = 22.0, 58.0

POWER_WARN_W = 1200
POWER_CLEAR_W = 1100

NO_DATA_SECS = 3 * SENSOR_INTERVAL
PERIODIC_TYPES = ("dht", "power", "leak")  # device types that must keep sending data

ALERT_COOLDOWN_SECS = 30
NO_COOLDOWN_RULES = ("leak", "fan_not_responding")

FAN_RESPONSE_TIMEOUT_SECS = 5
FAN_RETRY_SECS = 5
FAN_OFF_DELAY_SECS = 10

# --- Dashboard --------------------------------------------------------------
CHART_WINDOW_SECS = 300
MAX_ALERT_ROWS = 500  # finished alerts beyond this leave the status window

# --- Database ---------------------------------------------------------------
DB_PATH = Path(__file__).resolve().parent.parent / "database" / "rackwatch.db"
