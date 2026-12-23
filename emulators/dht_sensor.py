"""DHT emulator: publishes one rack's temperature and humidity.

Closed loop: it listens to the rack's fan status and cools while the fan is ON.
Run: python -m emulators.dht_sensor --rack rack1
"""
import random
from typing import Any

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton

from config import config
from emulators.base_window import EmulatorWindow, rack_from_args, run_emulator

NORMAL, HEAT, COOL = "Normal", "Heat-up", "Cool-down"


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def next_temperature(temp: float, mode: str, fan_on: bool) -> float:
    """Temperature after one interval. A running fan cools in every mode."""
    if mode == HEAT:
        change = config.HEAT_STEP
    elif mode == COOL:
        change = -config.COOL_STEP
    else:
        change = clamp(config.BASE_TEMP - temp, -config.NORMAL_MAX_STEP, config.NORMAL_MAX_STEP)
    if fan_on:
        change = min(change, -config.FAN_COOL_STEP)
    noise = random.uniform(-config.TEMP_NOISE, config.TEMP_NOISE)
    return clamp(temp + change + noise, config.TEMP_MIN, config.TEMP_MAX)


def next_humidity(hum: float) -> float:
    """Small random walk that is pulled back towards the base humidity."""
    return clamp(hum + (config.BASE_HUM - hum) * 0.1 + random.uniform(-0.5, 0.5), 0, 100)


class DhtSensor(EmulatorWindow):
    def __init__(self, rack: str):
        super().__init__(f"DHT sensor - {rack}", config.dht_id(rack), [config.topic_fan_status(rack)])
        self.rack = rack
        self.temp = config.BASE_TEMP
        self.hum = config.BASE_HUM
        self.mode = NORMAL
        self.fan_on = False

        self.reading_label = QLabel()
        self.reading_label.setAlignment(Qt.AlignCenter)
        self.reading_label.setStyleSheet("font-size: 26px; padding: 10px;")
        self.fan_label = QLabel()
        self.fan_label.setAlignment(Qt.AlignCenter)
        self.body.addWidget(self.reading_label)
        self.body.addWidget(self.fan_label)

        buttons = QHBoxLayout()
        self.mode_buttons = QButtonGroup(self)  # exclusive: one mode at a time
        for mode in (NORMAL, HEAT, COOL):
            button = QPushButton(mode, checkable=True, checked=mode == NORMAL)
            self.mode_buttons.addButton(button)
            buttons.addWidget(button)
        self.mode_buttons.buttonToggled.connect(self.change_mode)
        self.body.addLayout(buttons)

        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(int(config.SENSOR_INTERVAL * 1000))

    def change_mode(self, button: QPushButton, checked: bool) -> None:
        if checked:
            self.mode = button.text()

    def handle_message(self, topic: str, payload: Any, retained: bool) -> None:
        if isinstance(payload, dict) and payload.get("state") in ("ON", "OFF"):
            self.fan_on = payload["state"] == "ON"
            self.refresh()

    def tick(self) -> None:
        self.temp = next_temperature(self.temp, self.mode, self.fan_on)
        self.hum = next_humidity(self.hum)
        self.mqtt.publish(
            config.topic_env(self.rack),
            {"device_id": self.device_id, "temp": round(self.temp, 2), "hum": round(self.hum, 1)},
        )
        self.refresh()

    def refresh(self) -> None:
        self.reading_label.setText(f"{self.temp:.1f} °C   {self.hum:.0f} %")
        self.fan_label.setText("Fan ON: cooling" if self.fan_on else "Fan OFF")


if __name__ == "__main__":
    rack_name = rack_from_args("DHT sensor emulator")
    run_emulator(lambda: DhtSensor(rack_name))
