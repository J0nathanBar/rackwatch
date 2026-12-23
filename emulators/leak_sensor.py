"""Leak sensor emulator: reports whether there is water on the room's floor.

Run: python -m emulators.leak_sensor
"""
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QLabel, QPushButton

from config import config
from emulators.base_window import EmulatorWindow, run_emulator


class LeakSensor(EmulatorWindow):
    def __init__(self):
        super().__init__("Leak sensor - room", config.LEAK_ID)
        self.state_label = QLabel()
        self.state_label.setAlignment(Qt.AlignCenter)
        self.toggle = QPushButton("Water detected", checkable=True)
        self.toggle.toggled.connect(self.publish_reading)
        self.body.addWidget(self.state_label)
        self.body.addWidget(self.toggle)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.publish_reading)
        self.timer.start(int(config.SENSOR_INTERVAL * 1000))
        self.show_state()

    def show_state(self) -> None:
        text, color = ("WET", "#e5626a") if self.toggle.isChecked() else ("DRY", "#4cc38a")
        self.state_label.setText(text)
        self.state_label.setStyleSheet(f"font-size: 26px; font-weight: 600; padding: 10px; color: {color};")

    def publish_reading(self) -> None:
        self.show_state()
        self.mqtt.publish(config.topic_leak(), {"device_id": self.device_id, "wet": self.toggle.isChecked()})


if __name__ == "__main__":
    run_emulator(LeakSensor)
