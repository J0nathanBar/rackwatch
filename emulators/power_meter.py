"""Power meter emulator: publishes one rack's power draw, with a load slider.

Run: python -m emulators.power_meter --rack rack1
"""
import random

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QLabel, QSlider

from config import config
from emulators.base_window import EmulatorWindow, rack_from_args, run_emulator


class PowerMeter(EmulatorWindow):
    def __init__(self, rack: str):
        super().__init__(f"Power meter - {rack}", config.power_id(rack))
        self.rack = rack

        self.reading_label = QLabel()
        self.reading_label.setAlignment(Qt.AlignCenter)
        self.reading_label.setStyleSheet("font-size: 26px; padding: 10px;")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(config.POWER_MIN_W, config.POWER_MAX_W)
        self.slider.setPageStep(100)
        self.slider.setValue(config.POWER_BASE_W)
        self.load_label = QLabel()
        self.load_label.setAlignment(Qt.AlignCenter)
        self.body.addWidget(self.reading_label)
        self.body.addWidget(self.load_label)
        self.body.addWidget(self.slider)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.publish_reading)
        self.timer.start(int(config.SENSOR_INTERVAL * 1000))
        # A moved slider is published early, once it has settled
        self.settle_timer = QTimer(self, singleShot=True, interval=config.SETTLE_MS)
        self.settle_timer.timeout.connect(self.publish_reading)
        self.slider.valueChanged.connect(self.load_changed)

        self.show_load()
        self.reading_label.setText(f"{config.POWER_BASE_W} W")

    def show_load(self) -> None:
        self.load_label.setText(f"Load: {self.slider.value()} W")

    def load_changed(self) -> None:
        self.show_load()
        self.settle_timer.start()

    def publish_reading(self) -> None:
        watts = round(self.slider.value() + random.uniform(-config.POWER_NOISE_W, config.POWER_NOISE_W))
        self.mqtt.publish(config.topic_power(self.rack), {"device_id": self.device_id, "watts": watts})
        self.reading_label.setText(f"{watts} W")


if __name__ == "__main__":
    rack_name = rack_from_args("Power meter emulator")
    run_emulator(lambda: PowerMeter(rack_name))
