"""Window shared by all emulators: title, connection state and MQTT bridge."""
import argparse
import logging
import os
import sys
from typing import Any, Callable, Iterable

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from common.qt_bridge import MqttBridge
from config import config

STYLE = """
QWidget { background: #1e2430; color: #e6e9ef; font-family: "Segoe UI", sans-serif; font-size: 14px; }
QLabel#title { font-size: 17px; font-weight: 600; }
QPushButton { background: #313a4b; border: 1px solid #46516a; border-radius: 5px; padding: 8px 14px; }
QPushButton:hover { background: #3c475c; }
QPushButton:checked { background: #2f6fde; border-color: #2f6fde; }
QPushButton:disabled { color: #7d8799; }
"""


class EmulatorWindow(QWidget):
    """Base class. Subclasses add widgets to self.body and may override handle_message."""

    def __init__(self, title: str, device_id: str, subscriptions: Iterable[str] = ()):
        super().__init__()
        self.device_id = device_id
        self.setWindowTitle(f"RackWatch {title}")
        self.setMinimumWidth(340)

        heading = QLabel(title, objectName="title")
        heading.setAlignment(Qt.AlignCenter)
        self.connection_label = QLabel()
        self.connection_label.setAlignment(Qt.AlignCenter)
        self.body = QVBoxLayout()
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addLayout(self.body)
        layout.addStretch()
        layout.addWidget(self.connection_label)

        self.mqtt = MqttBridge(device_id, subscriptions, device_id)
        self.mqtt.connection_changed.connect(self.show_connection)
        self.mqtt.message_received.connect(self.handle_message)
        self.show_connection(False)

    def show_connection(self, connected: bool) -> None:
        text, color = ("connected", "#4cc38a") if connected else ("disconnected", "#e5626a")
        self.connection_label.setText(f"{self.device_id}: {text}")
        self.connection_label.setStyleSheet(f"color: {color};")

    def handle_message(self, topic: str, payload: Any, retained: bool) -> None:
        """Called on the Qt thread for every message on a subscribed topic."""


def rack_from_args(description: str) -> str:
    """Read the --rack command line option."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--rack", choices=config.RACKS, default=config.RACKS[0])
    return parser.parse_args().rack


def run_emulator(create_window: Callable[[], EmulatorWindow]) -> None:
    """Show an emulator window and run it until it is closed."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = create_window()
    window.show()
    window.mqtt.start()
    exit_code = app.exec_()
    # Leave without an MQTT DISCONNECT: a clean one would make the broker drop
    # the Last Will, and nobody would learn that this device went offline.
    logging.shutdown()
    os._exit(exit_code)
