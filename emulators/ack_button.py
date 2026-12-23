"""ACK button emulator: acknowledges the newest active alarm, or a chosen one.

Run: python -m emulators.ack_button
"""
from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QLabel, QPushButton

from config import config
from emulators.base_window import EmulatorWindow, run_emulator

NEWEST = "Newest alarm"


class AckButton(EmulatorWindow):
    def __init__(self):
        super().__init__("ACK button", config.ACK_ID, [config.topic_alert("ALARM")])
        self.active_alarms: dict[int, str] = {}  # alert id -> description
        self.connected = False

        self.count_label = QLabel()
        self.count_label.setAlignment(Qt.AlignCenter)
        self.alarm_box = QComboBox()
        self.button = QPushButton("ACK")
        self.button.setStyleSheet(
            "QPushButton { background: #c0392b; font-size: 32px; font-weight: 700; padding: 24px; }"
            "QPushButton:hover { background: #d64a3b; }"
            "QPushButton:disabled { background: #46516a; }"
        )
        self.button.clicked.connect(self.acknowledge)
        for widget in (self.count_label, self.alarm_box, self.button):
            self.body.addWidget(widget)

        self.mqtt.connection_changed.connect(self.set_connected)
        self.refresh()

    def set_connected(self, connected: bool) -> None:
        self.connected = connected
        self.refresh()

    def handle_message(self, topic: str, payload: Any, retained: bool) -> None:
        """Track active alarms. An alarm leaves the list once it is ACKED or CLEARED."""
        if not isinstance(payload, dict) or type(payload.get("id")) is not int:
            return
        if payload.get("state") == "ACTIVE":
            text = f"#{payload['id']} {payload.get('rack')}: {payload.get('message')}"
            self.active_alarms[payload["id"]] = text
        else:
            self.active_alarms.pop(payload["id"], None)
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the list, newest first, keeping the chosen alarm if it is still active."""
        chosen = self.alarm_box.currentData()
        self.alarm_box.clear()
        self.alarm_box.addItem(NEWEST, None)
        for alert_id in sorted(self.active_alarms, reverse=True):
            self.alarm_box.addItem(self.active_alarms[alert_id], alert_id)
        if chosen in self.active_alarms:
            self.alarm_box.setCurrentIndex(self.alarm_box.findData(chosen))
        count = len(self.active_alarms)
        self.count_label.setText(f"Active alarms: {count}" if count else "No active alarms")
        self.button.setEnabled(self.connected and count > 0)

    def acknowledge(self) -> None:
        alert_id = self.alarm_box.currentData()
        if alert_id is None:
            alert_id = max(self.active_alarms)
        self.mqtt.publish(config.topic_ack(), {"id": alert_id, "source": "button"})


if __name__ == "__main__":
    run_emulator(AckButton)
