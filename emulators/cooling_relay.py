"""Cooling relay emulator: switches one rack's fan on command.

Run: python -m emulators.cooling_relay --rack rack1
"""
from typing import Any

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QLabel

from config import config
from emulators.base_window import EmulatorWindow, rack_from_args, run_emulator


class CoolingRelay(EmulatorWindow):
    def __init__(self, rack: str):
        super().__init__(f"Cooling relay - {rack}", config.fan_id(rack), [config.topic_fan_command(rack)])
        self.rack = rack
        self.state = "OFF"
        self.source = "auto"  # who set the current state

        self.state_label = QLabel()
        self.state_label.setAlignment(Qt.AlignCenter)
        self.info_label = QLabel("Waiting for commands")
        self.info_label.setAlignment(Qt.AlignCenter)
        self.failure_box = QCheckBox("Simulate failure")
        self.failure_box.setStyleSheet(
            "QCheckBox::indicator { width: 16px; height: 16px; border: 2px solid #8a94a8; border-radius: 4px; }"
            "QCheckBox::indicator:checked { background: #e5626a; border-color: #e5626a; }"
        )
        for widget in (self.state_label, self.info_label, self.failure_box):
            self.body.addWidget(widget)

        self.mqtt.connection_changed.connect(self.announce_state)
        self.show_state()

    def show_state(self) -> None:
        color = "#2f9e6b" if self.state == "ON" else "#46516a"
        self.state_label.setText(f"FAN {self.state}")
        self.state_label.setStyleSheet(
            f"background: {color}; border-radius: 8px; font-size: 32px; font-weight: 700; padding: 22px;"
        )

    def announce_state(self, connected: bool) -> None:
        if connected:
            self.publish_state()

    def publish_state(self) -> None:
        self.mqtt.publish(
            config.topic_fan_status(self.rack),
            {"device_id": self.device_id, "state": self.state, "source": self.source},
            retain=True,
        )

    def handle_message(self, topic: str, payload: Any, retained: bool) -> None:
        # A retained command is an old one: obeying it could start the fan by surprise
        if retained or not isinstance(payload, dict):
            return
        command, source = payload.get("command"), payload.get("source")
        if command not in ("ON", "OFF") or source not in ("auto", "manual"):
            return
        if self.failure_box.isChecked():
            self.info_label.setText(f"Ignored {command} ({source}): simulated failure")
            return
        self.state, self.source = command, source
        self.info_label.setText(f"Last command: {command} ({source})")
        self.show_state()
        self.publish_state()


if __name__ == "__main__":
    rack_name = rack_from_args("Cooling relay emulator")
    run_emulator(lambda: CoolingRelay(rack_name))
