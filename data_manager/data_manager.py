"""Headless data manager: collects MQTT messages, stores them in SQLite, runs the
rules, and publishes Warning/Alarm messages and automatic fan commands.

Run: python -m data_manager.data_manager
"""
import logging
import math
import queue
import sqlite3
import time
from datetime import datetime, timezone
from functools import partial
from typing import Any, Callable

from common.limits import Limits, check_limits, default_limits
from common.mqtt_base import now_iso, publish_json, start_client
from config import config
from data_manager.rules import ACKED, ACTIVE, Action, AlertAction, FanCommand, RuleEngine
from database import db_helper

log = logging.getLogger("data_manager")

CONNECTION = "connection"  # inbox entry for broker up/down, next to the real topics
LOG_LEVELS = {"INFO": logging.INFO, "WARNING": logging.WARNING, "ALARM": logging.ERROR}


class BadMessage(ValueError):
    """Valid JSON whose content is not what the topic requires."""


def require_dict(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise BadMessage("expected a JSON object")
    return payload


def get_number(payload: dict, key: str) -> float:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise BadMessage(f"'{key}' must be a number")
    return float(value)


def get_choice(payload: dict, key: str, choices: tuple[str, ...]) -> str:
    value = payload.get(key)
    if value not in choices:
        raise BadMessage(f"'{key}' must be one of {', '.join(choices)}")
    return value


def get_timestamp(payload: dict) -> str:
    """The message time as UTC ISO-8601 text, so that DB rows sort correctly."""
    try:
        parsed = datetime.fromisoformat(payload["timestamp"])
        return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise BadMessage("'timestamp' must be ISO-8601") from None


class DataManager:
    """Takes messages off a queue and handles them on a single thread."""

    def __init__(self) -> None:
        self.inbox: queue.Queue[tuple[str, Any, bool]] = queue.Queue()
        self.db = db_helper.connect()
        db_helper.init_db(self.db)
        self.engine = RuleEngine(
            db_helper.query_next_alert_id(self.db), self._load_open_alerts(), self._load_limits()
        )
        self.routes = self._build_routes()
        self.client = None
        self.connected = False
        self.announced = False
        self.next_tick = 0.0

    def _load_open_alerts(self) -> list[AlertAction]:
        """Alerts left open by the previous run, so that they are not orphaned."""
        rows = db_helper.query_open_alerts(self.db)
        if rows:
            log.info("Reloaded %d open alert(s)", len(rows))
        return [
            AlertAction(r["id"], r["level"], r["rule"], r["rack"], r["message"], r["state"], r["acked_by"])
            for r in rows
        ]

    def _load_limits(self) -> Limits:
        """The defaults, with the values that were changed in the Settings tab."""
        try:
            return check_limits({**default_limits(), **db_helper.query_settings(self.db)})
        except ValueError as error:
            log.warning("Stored settings are not valid, using the defaults: %s", error)
            return default_limits()

    def _build_routes(self) -> dict[str, Callable[[Any, bool], None]]:
        """Map each topic to its handler."""
        routes: dict[str, Callable[[Any, bool], None]] = {
            CONNECTION: self.on_connection,
            config.topic_leak(): self.on_leak,
            config.topic_ack(): self.on_ack,
            config.topic_settings_set(): self.on_settings,
        }
        for rack in config.RACKS:
            routes[config.topic_env(rack)] = partial(self.on_env, rack)
            routes[config.topic_power(rack)] = partial(self.on_power, rack)
            routes[config.topic_setpoint(rack)] = partial(self.on_setpoint, rack)
            routes[config.topic_fan_command(rack)] = partial(self.on_fan_command, rack)
            routes[config.topic_fan_status(rack)] = partial(self.on_fan_status, rack)
        for device_id in config.DEVICES:
            routes[config.topic_device_status(device_id)] = partial(self.on_device_status, device_id)
        return routes

    # --- Main loop ----------------------------------------------------------
    def run(self) -> None:
        # These callbacks run on paho's thread, so they only fill the inbox
        self.client = start_client(
            "data_manager",
            [config.topic_all()],
            on_message=lambda topic, payload, retained: self.inbox.put((topic, payload, retained)),
            on_connection=lambda up: self.inbox.put((CONNECTION, up, False)),
        )
        log.info("Started. Broker %s:%s, database %s", config.BROKER_HOST, config.BROKER_PORT, config.DB_PATH)
        try:
            while True:
                try:
                    self.handle(*self.inbox.get(timeout=0.2))
                except queue.Empty:
                    pass
                self.tick()
        except KeyboardInterrupt:
            log.info("Stopped")
        finally:
            self.client.disconnect()
            self.client.loop_stop()
            self.db.close()

    def handle(self, topic: str, payload: Any, retained: bool) -> None:
        """Dispatch one message. Bad input or a DB error is logged, never fatal."""
        handler = self.routes.get(topic)
        if handler is None:
            return
        try:
            handler(payload, retained)
        except BadMessage as error:
            log.warning("Skipped bad message on %s: %s", topic, error)

    def tick(self) -> None:
        """Run the timed rules once a second.

        They pause while the broker is away: sensors would look silent, and fan
        commands could not be delivered.
        """
        now = time.monotonic()
        if self.connected and now >= self.next_tick:
            self.next_tick = now + 1
            self.perform(self.engine.tick(now))

    def perform(self, actions: list[Action]) -> None:
        """Carry out what the rule engine decided."""
        for action in actions:
            if isinstance(action, FanCommand):
                log.info("%s fan: sending %s (auto)", action.rack, action.command)
                publish_json(
                    self.client, config.topic_fan_command(action.rack), {"command": action.command, "source": "auto"}
                )
            else:
                self.emit_alert(action)

    def emit_alert(self, alert: AlertAction) -> None:
        """Store an alert's new state and publish it on its level topic."""
        timestamp = now_iso()
        if alert.state == ACTIVE:
            self.save(
                db_helper.insert_alert,
                alert.id, timestamp, alert.level, alert.rule, alert.rack, alert.message, alert.state,
            )
        elif alert.state == ACKED:
            self.save(db_helper.mark_alert_acked, alert.id, timestamp, alert.acked_by)
        else:
            self.save(db_helper.mark_alert_cleared, alert.id, timestamp)
        log.log(
            LOG_LEVELS[alert.level], "#%d %s %s %s: %s", alert.id, alert.state, alert.rack, alert.rule, alert.message
        )
        publish_json(
            self.client,
            config.topic_alert(alert.level),
            {
                "id": alert.id,
                "level": alert.level,
                "rule": alert.rule,
                "rack": alert.rack,
                "message": alert.message,
                "state": alert.state,
                "timestamp": timestamp,
            },
        )

    def save(self, db_function: Callable, *args: Any) -> Any:
        """Write to the DB. A failed write is logged; alarms and cooling must go on."""
        try:
            return db_function(self.db, *args)
        except sqlite3.Error:
            log.exception("Database error in %s", db_function.__name__)
            return None

    # --- Handlers -----------------------------------------------------------
    def on_connection(self, up: bool, _retained: bool) -> None:
        log.info("Broker %s", "connected" if up else "connection lost")
        now = time.monotonic()
        self.connected = up
        if up:
            self.engine.on_reconnected(now)
            self.next_tick = now + 1  # let the retained messages arrive first
            self.publish_limits()
            if not self.announced:
                self.announced = True
                self.perform([self.engine.manager_started()])

    def on_env(self, rack: str, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        temp, hum = get_number(payload, "temp"), get_number(payload, "hum")
        self.store_readings(config.dht_id(rack), rack, payload, [("temp", temp, "°C"), ("hum", hum, "%")])
        now = time.monotonic()
        self.perform(self.engine.on_temp(rack, temp, now) + self.engine.on_humidity(rack, hum, now))

    def on_power(self, rack: str, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        watts = get_number(payload, "watts")
        self.store_readings(config.power_id(rack), rack, payload, [("watts", watts, "W")])
        self.perform(self.engine.on_power(rack, watts, time.monotonic()))

    def on_leak(self, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        wet = payload.get("wet")
        if not isinstance(wet, bool):
            raise BadMessage("'wet' must be true or false")
        self.store_readings(config.LEAK_ID, config.ROOM, payload, [("leak", float(wet), "bool")])
        self.perform(self.engine.on_leak(wet, time.monotonic()))

    def on_setpoint(self, rack: str, payload: Any, retained: bool) -> None:
        payload = require_dict(payload)
        value = get_number(payload, "max_temp")
        if not config.SETPOINT_MIN <= value <= config.SETPOINT_MAX:
            raise BadMessage(f"'max_temp' must be {config.SETPOINT_MIN:g}-{config.SETPOINT_MAX:g}")
        self.save(
            db_helper.insert_actuator_change, get_timestamp(payload), config.KNOB_ID, rack, f"{value:.1f}", "knob"
        )
        self.perform(self.engine.on_setpoint(rack, value, time.monotonic(), retained))

    def on_fan_command(self, rack: str, payload: Any, retained: bool) -> None:
        """Watch for manual commands. The automatic ones are our own."""
        payload = require_dict(payload)
        command = get_choice(payload, "command", ("ON", "OFF"))
        source = get_choice(payload, "source", ("auto", "manual"))
        if source == "manual" and not retained:
            log.info("%s fan: manual %s", rack, command)
            self.perform(self.engine.on_manual_command(rack, command, time.monotonic()))

    def on_fan_status(self, rack: str, payload: Any, retained: bool) -> None:
        payload = require_dict(payload)
        state = get_choice(payload, "state", ("ON", "OFF"))
        source = get_choice(payload, "source", ("auto", "manual"))
        self.save(
            db_helper.insert_actuator_change, get_timestamp(payload), config.fan_id(rack), rack, state, source
        )
        self.perform(self.engine.on_fan_status(rack, state, source, time.monotonic(), retained))

    def on_device_status(self, device_id: str, payload: Any, retained: bool) -> None:
        if payload not in ("online", "offline"):
            raise BadMessage("status must be \"online\" or \"offline\"")
        # A retained status is old news: keep the last_seen time already stored
        self.store_device(device_id, payload, None if retained else now_iso())
        self.perform(self.engine.on_device_status(device_id, payload, time.monotonic(), retained))

    def on_ack(self, payload: Any, retained: bool) -> None:
        payload = require_dict(payload)
        alert_id = payload.get("id")
        if type(alert_id) is not int:
            raise BadMessage("'id' must be an integer")
        source = get_choice(payload, "source", ("button", "gui"))
        if not retained:
            self.perform(self.engine.on_ack(alert_id, source, time.monotonic()))

    def on_settings(self, payload: Any, retained: bool) -> None:
        """Check, store and apply new limits, then tell everyone what is in use."""
        changes = {key: value for key, value in require_dict(payload).items() if key != "timestamp"}
        if retained:
            return
        try:
            limits = check_limits({**self.engine.limits, **changes})
        except ValueError as error:
            raise BadMessage(str(error)) from None
        defaults = default_limits()
        changed = {name: value for name, value in limits.items() if value != defaults[name]}
        self.save(db_helper.replace_settings, changed, now_iso())
        self.perform(self.engine.on_limits(limits))
        self.publish_limits()

    def publish_limits(self) -> None:
        publish_json(self.client, config.topic_settings_current(), self.engine.limits, retain=True)

    # --- Storage helpers ----------------------------------------------------
    def store_readings(
        self, device_id: str, rack: str, payload: dict, readings: list[tuple[str, float, str]]
    ) -> None:
        timestamp = get_timestamp(payload)
        for metric, value, unit in readings:
            self.save(db_helper.insert_reading, timestamp, device_id, rack, metric, value, unit)
        self.store_device(device_id, "online", now_iso())
        log.info("%s %s", device_id, " ".join(f"{metric}={value:g}" for metric, value, _ in readings))
        self.perform(self.engine.on_device_data(device_id, time.monotonic()))

    def store_device(self, device_id: str, status: str, last_seen: str | None) -> None:
        device_type, rack = config.DEVICES[device_id]
        self.save(db_helper.upsert_device, device_id, device_type, rack, status, last_seen)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    DataManager().run()
