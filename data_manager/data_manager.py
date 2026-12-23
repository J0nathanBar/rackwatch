"""Headless data manager: collects MQTT messages and stores them in SQLite."""
import logging
import math
import queue
import sqlite3
from datetime import datetime, timezone
from functools import partial
from typing import Any, Callable

from common.mqtt_base import now_iso, start_client
from config import config
from database import db_helper

log = logging.getLogger("data_manager")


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
        self.routes = self._build_routes()

    def _build_routes(self) -> dict[str, Callable[[Any, bool], None]]:
        """Map each topic to its handler."""
        routes: dict[str, Callable[[Any, bool], None]] = {config.topic_leak(): self.on_leak}
        for rack in config.RACKS:
            routes[config.topic_env(rack)] = partial(self.on_env, rack)
            routes[config.topic_power(rack)] = partial(self.on_power, rack)
            routes[config.topic_setpoint(rack)] = partial(self.on_setpoint, rack)
            routes[config.topic_fan_status(rack)] = partial(self.on_fan_status, rack)
        for device_id in config.DEVICES:
            routes[config.topic_device_status(device_id)] = partial(self.on_device_status, device_id)
        return routes

    # --- Main loop ----------------------------------------------------------
    def run(self) -> None:
        client = start_client(
            "data_manager",
            [config.topic_all()],
            on_message=lambda topic, payload, retained: self.inbox.put((topic, payload, retained)),
            on_connection=lambda up: log.info("Broker %s", "connected" if up else "connection lost"),
        )
        log.info("Started. Broker %s:%s, database %s", config.BROKER_HOST, config.BROKER_PORT, config.DB_PATH)
        try:
            while True:
                try:
                    self.handle(*self.inbox.get(timeout=1))
                except queue.Empty:
                    pass
        except KeyboardInterrupt:
            log.info("Stopped")
        finally:
            client.disconnect()
            client.loop_stop()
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
        except sqlite3.Error:
            log.exception("Database error while handling %s", topic)

    # --- Handlers -----------------------------------------------------------
    def on_env(self, rack: str, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        temp, hum = get_number(payload, "temp"), get_number(payload, "hum")
        self.store_readings(config.dht_id(rack), rack, payload, [("temp", temp, "°C"), ("hum", hum, "%")])

    def on_power(self, rack: str, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        self.store_readings(config.power_id(rack), rack, payload, [("watts", get_number(payload, "watts"), "W")])

    def on_leak(self, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        wet = payload.get("wet")
        if not isinstance(wet, bool):
            raise BadMessage("'wet' must be true or false")
        self.store_readings(config.LEAK_ID, config.ROOM, payload, [("leak", float(wet), "bool")])

    def on_setpoint(self, rack: str, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        value = get_number(payload, "max_temp")
        if db_helper.insert_actuator_change(
            self.db, get_timestamp(payload), config.KNOB_ID, rack, f"{value:.1f}", "knob"
        ):
            log.info("%s setpoint is %.1f C", rack, value)

    def on_fan_status(self, rack: str, payload: Any, _retained: bool) -> None:
        payload = require_dict(payload)
        state = get_choice(payload, "state", ("ON", "OFF"))
        source = get_choice(payload, "source", ("auto", "manual"))
        if db_helper.insert_actuator_change(
            self.db, get_timestamp(payload), config.fan_id(rack), rack, state, source
        ):
            log.info("%s fan is %s (%s)", rack, state, source)

    def on_device_status(self, device_id: str, payload: Any, retained: bool) -> None:
        if payload not in ("online", "offline"):
            raise BadMessage("status must be \"online\" or \"offline\"")
        # A retained status is old news: keep the last_seen time already stored
        self.store_device(device_id, payload, None if retained else now_iso())
        log.info("%s is %s%s", device_id, payload, " (retained)" if retained else "")

    # --- Storage helpers ----------------------------------------------------
    def store_readings(
        self, device_id: str, rack: str, payload: dict, readings: list[tuple[str, float, str]]
    ) -> None:
        timestamp = get_timestamp(payload)
        for metric, value, unit in readings:
            db_helper.insert_reading(self.db, timestamp, device_id, rack, metric, value, unit)
        self.store_device(device_id, "online", now_iso())
        log.info("%s %s", device_id, " ".join(f"{metric}={value:g}" for metric, value, _ in readings))

    def store_device(self, device_id: str, status: str, last_seen: str | None) -> None:
        device_type, rack = config.DEVICES[device_id]
        db_helper.upsert_device(self.db, device_id, device_type, rack, status, last_seen)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    DataManager().run()
