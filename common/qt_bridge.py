"""Bridge between the MQTT network thread and the Qt GUI thread."""
from typing import Any, Iterable, Optional

from PyQt5.QtCore import QObject, pyqtSignal

from common.mqtt_base import publish_json, start_client


class MqttBridge(QObject):
    """Turns MQTT callbacks into signals, so widgets change only on the Qt thread."""

    message_received = pyqtSignal(str, object, bool)  # topic, payload, retained
    connection_changed = pyqtSignal(bool)

    def __init__(self, name: str, subscriptions: Iterable[str] = (), device_id: Optional[str] = None):
        super().__init__()
        self._name = name
        self._subscriptions = list(subscriptions)
        self._device_id = device_id
        self._client = None

    def start(self) -> None:
        """Connect to the broker. Call this after the signals are connected."""
        self._client = start_client(
            self._name,
            self._subscriptions,
            on_message=self.message_received.emit,
            on_connection=self.connection_changed.emit,
            device_id=self._device_id,
        )

    def stop(self) -> None:
        """Disconnect cleanly and end the network thread."""
        if self._client:
            self._client.disconnect()
            self._client.loop_stop()

    def publish(self, topic: str, payload: Any, retain: bool = False) -> None:
        if self._client:
            publish_json(self._client, topic, payload, retain)
