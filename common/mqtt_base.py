"""Shared MQTT helper: client setup, JSON publishing and safe JSON decoding."""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

import paho.mqtt.client as mqtt

from config import config

log = logging.getLogger(__name__)

MessageHandler = Callable[[str, Any, bool], None]  # topic, payload, retained
ConnectionHandler = Callable[[bool], None]


def now_iso() -> str:
    """Current UTC time in the format used by every message and DB row."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def decode_json(raw: bytes) -> Optional[Any]:
    """Decode a JSON payload, or return None if it is malformed."""
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # also covers bad UTF-8
        return None


def publish_json(client: mqtt.Client, topic: str, payload: Any, retain: bool = False) -> None:
    """Publish a payload as JSON. Dicts get a timestamp if they have none.

    Nothing is sent while offline. paho would queue the messages and replay them
    after reconnecting, and a burst of old readings would look like a live change.
    """
    if not client.is_connected():
        return
    if isinstance(payload, dict):
        payload = {**payload, "timestamp": payload.get("timestamp") or now_iso()}
    client.publish(topic, json.dumps(payload), qos=config.QOS, retain=retain)


def start_client(
    name: str,
    subscriptions: Iterable[str],
    on_message: MessageHandler,
    on_connection: Optional[ConnectionHandler] = None,
    device_id: Optional[str] = None,
) -> mqtt.Client:
    """Start a client that connects, and reconnects, in a background thread.

    The handlers run on that thread. When device_id is given, the client also
    announces "online" and registers a retained "offline" Last Will.
    """
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"{config.CLIENT_ID_PREFIX}-{name}-{uuid.uuid4().hex[:8]}",
    )
    topics = [(topic, config.QOS) for topic in subscriptions]
    if device_id:
        status_topic = config.topic_device_status(device_id)
        client.will_set(status_topic, json.dumps("offline"), qos=config.QOS, retain=True)

    def handle_connect(_client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            log.warning("Broker refused the connection: %s", reason_code)
            return
        if topics:
            client.subscribe(topics)
        if device_id:
            publish_json(client, status_topic, "online", retain=True)
        if on_connection:
            on_connection(True)

    def handle_disconnect(_client, _userdata, _flags, _reason_code, _properties) -> None:
        if on_connection:
            on_connection(False)

    def handle_message(_client, _userdata, message: mqtt.MQTTMessage) -> None:
        payload = decode_json(message.payload)
        if payload is None:
            log.warning("Skipped malformed JSON on %s: %r", message.topic, message.payload[:80])
            return
        on_message(message.topic, payload, message.retain)

    client.on_connect = handle_connect
    client.on_disconnect = handle_disconnect
    client.on_message = handle_message
    client.reconnect_delay_set(min_delay=1, max_delay=5)
    client.connect_async(config.BROKER_HOST, config.BROKER_PORT, config.KEEPALIVE_SECS)
    client.loop_start()
    return client
