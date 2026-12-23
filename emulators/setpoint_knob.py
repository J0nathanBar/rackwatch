"""Setpoint knob emulator: a dial that sets the maximum temperature of a rack.

Run: python -m emulators.setpoint_knob
"""
from typing import Any

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QComboBox, QDial, QLabel, QPushButton

from config import config
from emulators.base_window import EmulatorWindow, run_emulator


class SetpointKnob(EmulatorWindow):
    def __init__(self):
        self.racks_by_topic = {config.topic_setpoint(rack): rack for rack in config.RACKS}
        super().__init__("Setpoint knob", config.KNOB_ID, self.racks_by_topic)
        self.setpoints = {rack: config.DEFAULT_SETPOINT for rack in config.RACKS}
        self.rack = config.RACKS[0]

        self.rack_box = QComboBox()
        self.rack_box.addItems(config.RACKS)
        self.value_label = QLabel()
        self.value_label.setAlignment(Qt.AlignCenter)
        self.value_label.setStyleSheet("font-size: 26px; padding: 6px;")
        # QDial counts in whole numbers, so one unit is one SETPOINT_STEP
        self.dial = QDial(notchesVisible=True)
        self.dial.setRange(
            round(config.SETPOINT_MIN / config.SETPOINT_STEP), round(config.SETPOINT_MAX / config.SETPOINT_STEP)
        )
        self.dial.setPageStep(2)
        self.dial.setMinimumHeight(140)
        self.reset_button = QPushButton(f"Reset to default ({config.DEFAULT_SETPOINT:g} °C)")
        for widget in (self.rack_box, self.value_label, self.dial, self.reset_button):
            self.body.addWidget(widget)

        self.settle_timer = QTimer(self, singleShot=True, interval=config.SETTLE_MS)
        self.settle_timer.timeout.connect(self.publish_setpoint)
        self.rack_box.currentTextChanged.connect(self.select_rack)
        self.dial.valueChanged.connect(self.dial_moved)
        self.reset_button.clicked.connect(self.reset_setpoint)
        self.mqtt.connection_changed.connect(self.set_controls_enabled)

        self.set_controls_enabled(False)
        self.show_setpoint()

    def set_controls_enabled(self, enabled: bool) -> None:
        """Lock the dial while offline: a change made then would be lost."""
        self.settle_timer.stop()
        self.dial.setEnabled(enabled)
        self.reset_button.setEnabled(enabled)

    def select_rack(self, rack: str) -> None:
        if self.settle_timer.isActive():  # finish the change of the previous rack first
            self.publish_setpoint()
        self.rack = rack
        self.show_setpoint()

    def show_setpoint(self) -> None:
        """Show the selected rack's setpoint without publishing it again."""
        value = self.setpoints[self.rack]
        self.dial.blockSignals(True)
        self.dial.setValue(round(value / config.SETPOINT_STEP))
        self.dial.blockSignals(False)
        self.value_label.setText(f"{value:.1f} °C")

    def dial_moved(self, position: int) -> None:
        self.setpoints[self.rack] = position * config.SETPOINT_STEP
        self.value_label.setText(f"{self.setpoints[self.rack]:.1f} °C")
        self.settle_timer.start()

    def reset_setpoint(self) -> None:
        self.setpoints[self.rack] = config.DEFAULT_SETPOINT
        self.show_setpoint()
        self.publish_setpoint()

    def publish_setpoint(self) -> None:
        self.settle_timer.stop()
        self.mqtt.publish(
            config.topic_setpoint(self.rack), {"max_temp": self.setpoints[self.rack]}, retain=True
        )

    def handle_message(self, topic: str, payload: Any, retained: bool) -> None:
        """Follow the setpoint stored on the broker, except while the dial is moving."""
        rack = self.racks_by_topic.get(topic)
        value = payload.get("max_temp") if isinstance(payload, dict) else None
        if rack is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return
        if not config.SETPOINT_MIN <= value <= config.SETPOINT_MAX:
            return
        if rack == self.rack and self.settle_timer.isActive():
            return
        self.setpoints[rack] = float(value)
        if rack == self.rack:
            self.show_setpoint()


if __name__ == "__main__":
    run_emulator(SetpointKnob)
