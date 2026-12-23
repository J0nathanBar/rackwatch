"""Pure rule engine: takes events plus the current time, returns actions.

It knows nothing about MQTT, the database or the clock. `now` is any steadily
increasing number of seconds, so tests can pass in whatever time they need.
"""
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from typing import Iterable, Optional, Union

from common.limits import Limits, default_limits, describe_changes
from config import config

INFO, WARNING, ALARM = "INFO", "WARNING", "ALARM"
ACTIVE, ACKED, CLEARED = "ACTIVE", "ACKED", "CLEARED"

Key = tuple[str, str]  # (rack, rule)


@dataclass(frozen=True)
class AlertAction:
    """Publish and store this alert in its new state."""

    id: int
    level: str
    rule: str
    rack: str
    message: str
    state: str = ACTIVE
    acked_by: Optional[str] = None


@dataclass(frozen=True)
class FanCommand:
    """Send an automatic command to a rack's fan."""

    rack: str
    command: str


Action = Union[AlertAction, FanCommand]


@dataclass
class Fan:
    """What the engine knows about one rack's fan."""

    state: Optional[str] = None  # last reported state
    source: Optional[str] = None  # who set it: auto or manual
    held_off: bool = False  # an operator switched it off during an alarm
    waiting_since: Optional[float] = None  # first automatic ON without an answer
    next_on: float = 0.0  # when to repeat the ON command
    off_due: Optional[float] = None  # when to send the OFF command


class RuleEngine:
    """Holds the state of all rules. Every on_* method returns the actions to take."""

    def __init__(
        self, next_id: int = 1, open_alerts: Iterable[AlertAction] = (), limits: Optional[Limits] = None
    ):
        self.limits = limits or default_limits()
        self._next_id = next_id
        self._open = {(alert.rack, alert.rule): alert for alert in open_alerts}
        # Conditions that hold right now. One may have no open alert during a cooldown.
        self._conditions: dict[Key, tuple[str, str]] = {
            key: (alert.level, alert.message) for key, alert in self._open.items()
        }
        self._cooldown_until: dict[Key, float] = {}
        self._setpoints = {rack: config.DEFAULT_SETPOINT for rack in config.RACKS}
        self._temps: dict[str, float] = {}
        self._history: dict[str, deque[tuple[float, float]]] = defaultdict(deque)
        self._fans = {rack: Fan() for rack in config.RACKS}
        self._device_state: dict[str, str] = {}
        self._last_data: dict[str, float] = {}

    # --- Sensor events ------------------------------------------------------
    def on_temp(self, rack: str, temp: float, now: float) -> list[Action]:
        self._temps[rack] = temp
        return self._check_rate(rack, temp, now) + self._check_temp(rack, now)

    def on_humidity(self, rack: str, hum: float, now: float) -> list[Action]:
        low, high = self.limits["hum_low"], self.limits["hum_high"]
        gap = config.HUM_GAP if (rack, "humidity") in self._conditions else 0
        bad = not low + gap <= hum <= high - gap
        message = f"Humidity {hum:.1f}% is outside {low:g}-{high:g}%"
        return self._update(rack, "humidity", WARNING, bad, message, now)

    def on_power(self, rack: str, watts: float, now: float) -> list[Action]:
        limit = self.limits["power_warn"]
        message = f"Power {watts:.0f} W is above {limit:g} W"
        return self._check_high(rack, "power", WARNING, watts, limit, limit - config.POWER_GAP_W, message, now)

    def on_leak(self, wet: bool, now: float) -> list[Action]:
        return self._update(config.ROOM, "leak", ALARM, wet, "Water detected on the floor", now)

    # --- Settings -----------------------------------------------------------
    def on_limits(self, limits: Limits) -> list[Action]:
        """Use new limits from the next reading on."""
        changes = describe_changes(self.limits, limits)
        self.limits = limits
        return [self._info("settings_changed", config.ROOM, changes)] if changes else []

    # --- Setpoint and fan events --------------------------------------------
    def on_setpoint(self, rack: str, value: float, now: float, retained: bool = False) -> list[Action]:
        """Store a setpoint and re-check the last temperature against it."""
        old, self._setpoints[rack] = self._setpoints[rack], value
        actions: list[Action] = []
        if value != old and not retained:
            actions.append(self._info("setpoint_changed", rack, f"Setpoint changed from {old:.1f} to {value:.1f} °C"))
        if rack in self._temps:
            actions += self._check_temp(rack, now)
        return actions

    def on_fan_status(
        self, rack: str, state: str, source: str, now: float, retained: bool = False
    ) -> list[Action]:
        fan = self._fans[rack]
        old, fan.state, fan.source = fan.state, state, source
        actions: list[Action] = []
        if not retained and state != (old or "OFF"):
            actions.append(self._info(f"fan_{state.lower()}", rack, f"Fan switched {state} ({source})"))
        return actions + self._control_fan(rack, now)

    def on_manual_command(self, rack: str, command: str, now: float) -> list[Action]:
        """Manual wins: an OFF during an alarm holds until that alarm condition ends."""
        self._fans[rack].held_off = command == "OFF" and self._cooling_needed(rack)
        return self._control_fan(rack, now)

    # --- Device health ------------------------------------------------------
    def on_device_status(self, device_id: str, status: str, now: float, retained: bool = False) -> list[Action]:
        """Handle "online"/"offline". A retained "offline" is old news and raises nothing."""
        if status == "online":
            return self._device_is_online(device_id, now, silent=retained)
        self._device_state[device_id] = "offline"
        self._last_data.pop(device_id, None)
        rack = config.DEVICES[device_id][1]
        actions: list[Action] = []
        if not retained:
            actions += self._update(rack, _offline_rule(device_id), WARNING, True, f"{device_id} is offline", now)
        return actions + (self._control_fan(rack, now) if rack in self._fans else [])

    def on_device_data(self, device_id: str, now: float) -> list[Action]:
        """Any data proves that the device is online."""
        return self._device_is_online(device_id, now)

    def on_reconnected(self, now: float) -> None:
        """The manager itself was offline, so silence in that time proves nothing."""
        self._last_data = {device_id: now for device_id in self._last_data}

    # --- Operator and time --------------------------------------------------
    def on_ack(self, alert_id: int, source: str, now: float) -> list[Action]:
        for key, alert in self._open.items():
            if alert.id == alert_id and alert.state == ACTIVE:
                acked = replace(alert, state=ACKED, acked_by=source)
                self._open[key] = acked
                # A leak that has already dried up was only waiting for this
                return [acked] + ([] if key in self._conditions else self._clear(key, now))
        return []

    def tick(self, now: float) -> list[Action]:
        """Run everything that depends on time passing. Call about once a second."""
        actions: list[Action] = []
        for device_id, last in self._last_data.items():
            if now - last > config.NO_DATA_SECS:
                message = f"{device_id} has sent no data for {config.NO_DATA_SECS:g} s"
                rack = config.DEVICES[device_id][1]
                actions += self._update(rack, _offline_rule(device_id), WARNING, True, message, now)
        for rack in self._fans:
            actions += self._control_fan(rack, now)
        for key in list(self._conditions):  # alerts that were waiting for a cooldown
            actions += self._raise(key, now)
        return actions

    def manager_started(self) -> AlertAction:
        return self._info("manager_started", config.ROOM, "Data manager started")

    # --- Temperature rules --------------------------------------------------
    def _check_temp(self, rack: str, now: float) -> list[Action]:
        temp, setpoint = self._temps[rack], self._setpoints[rack]
        warn_at = setpoint - self.limits["warning_margin"]
        actions = self._check_high(
            rack, "temp_warning", WARNING, temp, warn_at, warn_at - config.WARNING_GAP,
            f"Temperature {temp:.2f} °C is above {warn_at:.1f} °C, close to the setpoint", now,
        )
        actions += self._check_high(
            rack, "temp_alarm", ALARM, temp, setpoint, setpoint - config.ALARM_GAP,
            f"Temperature {temp:.2f} °C is above the setpoint {setpoint:.1f} °C", now,
        )
        return actions + self._control_fan(rack, now)

    def _check_rate(self, rack: str, temp: float, now: float) -> list[Action]:
        history = self._history[rack]
        history.append((now, temp))
        while now - history[0][0] > config.RATE_WINDOW_SECS:
            history.popleft()
        rise = temp - min(value for _, value in history)
        message = f"Temperature rose {rise:.2f} °C within {config.RATE_WINDOW_SECS} s"
        limit = self.limits["rate_limit"]
        return self._check_high(
            rack, "temp_rate", WARNING, rise, limit, limit * config.RATE_CLEAR_FACTOR, message, now
        )

    # --- Automatic cooling --------------------------------------------------
    def _cooling_needed(self, rack: str) -> bool:
        return (rack, "temp_alarm") in self._conditions

    def _control_fan(self, rack: str, now: float) -> list[Action]:
        """Compare what the fan should do with what it reports, and act on it."""
        fan = self._fans[rack]
        relay_offline = self._device_state.get(config.fan_id(rack)) == "offline"
        running = fan.state == "ON" and not relay_offline
        actions: list[Action] = []

        if self._cooling_needed(rack):
            fan.off_due = None
            if running or fan.held_off:
                fan.waiting_since = None
            else:
                if fan.waiting_since is None:
                    fan.waiting_since = fan.next_on = now
                if now >= fan.next_on:
                    fan.next_on = now + config.FAN_RETRY_SECS
                    actions.append(FanCommand(rack, "ON"))
        else:
            fan.held_off = False
            fan.waiting_since = None
            if not (running and fan.source == "auto"):
                fan.off_due = None
            elif fan.off_due is None:
                fan.off_due = now + self.limits["fan_off_delay"]
            elif now >= fan.off_due:
                fan.off_due = now + config.FAN_RETRY_SECS  # repeat if the fan ignores it
                actions.append(FanCommand(rack, "OFF"))

        if fan.waiting_since is None:
            failed = False
        else:
            # An alert reloaded after a restart stays open while the fan is still not answering
            failed = (
                now - fan.waiting_since >= self.limits["fan_timeout"]
                or (rack, "fan_not_responding") in self._conditions
            )
        message = f"No answer from the fan {self.limits['fan_timeout']:g} s after an automatic ON"
        return actions + self._update(rack, "fan_not_responding", ALARM, failed, message, now)

    # --- Device helpers -----------------------------------------------------
    def _device_is_online(self, device_id: str, now: float, silent: bool = False) -> list[Action]:
        device_type, rack = config.DEVICES[device_id]
        if device_type in config.PERIODIC_TYPES:
            self._last_data[device_id] = now
        rule = _offline_rule(device_id)
        was_online = self._device_state.get(device_id) == "online" and (rack, rule) not in self._conditions
        if was_online:
            return []
        self._device_state[device_id] = "online"
        actions = self._update(rack, rule, WARNING, False, "", now)
        if not silent:
            actions.append(self._info("device_online", rack, f"{device_id} is online"))
        return actions

    # --- Alert lifecycle ----------------------------------------------------
    def _check_high(
        self, rack: str, rule: str, level: str, value: float, raise_above: float, clear_below: float,
        message: str, now: float,
    ) -> list[Action]:
        """Threshold with hysteresis: starts above one limit, ends below a lower one."""
        if (rack, rule) in self._conditions:
            active = value >= clear_below
        else:
            active = value > raise_above
        return self._update(rack, rule, level, active, message, now)

    def _update(self, rack: str, rule: str, level: str, active: bool, message: str, now: float) -> list[Action]:
        """Record whether a condition holds, and raise or clear its alert."""
        key = (rack, rule)
        if active:
            self._conditions[key] = (level, message)
            return self._raise(key, now)
        self._conditions.pop(key, None)
        alert = self._open.get(key)
        if alert is None or (rule == "leak" and alert.state == ACTIVE):
            return []  # nothing open, or a leak that nobody has acknowledged yet
        return self._clear(key, now)

    def _raise(self, key: Key, now: float) -> list[Action]:
        """Open an alert unless one is open already or its cooldown is running."""
        if key in self._open or now < self._cooldown_until.get(key, now):
            return []
        rack, rule = key
        level, message = self._conditions[key]
        self._open[key] = AlertAction(self._new_id(), level, rule, rack, message)
        return [self._open[key]]

    def _clear(self, key: Key, now: float) -> list[Action]:
        alert = self._open.pop(key)
        if alert.rule not in config.NO_COOLDOWN_RULES:
            self._cooldown_until[key] = now + self.limits["cooldown"]
        return [replace(alert, state=CLEARED)]

    def _info(self, rule: str, rack: str, message: str) -> AlertAction:
        """An INFO event. It has no lifecycle, so it is never kept as open."""
        return AlertAction(self._new_id(), INFO, rule, rack, message)

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id - 1


def _offline_rule(device_id: str) -> str:
    return f"device_offline:{device_id}"
