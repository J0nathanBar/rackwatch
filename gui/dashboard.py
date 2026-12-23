"""Main dashboard: live tiles, chart, alert status window, fan control, history and settings.

Run: python -m gui.dashboard
"""
import logging
import sqlite3
import sys
import time
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Callable

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QPushButton, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from common.limits import Limits
from common.qt_bridge import MqttBridge
from config import config
from database import db_helper
from gui import theme
from gui.history_tab import HistoryTab
from gui.settings_tab import SettingsTab
from gui.widgets import RackTile, RoomBanner, TimeChart, fill_row, local_time, make_table, to_epoch

log = logging.getLogger("dashboard")

LEVELS = ("INFO", "WARNING", "ALARM")
STATES = ("ACTIVE", "ACKED", "CLEARED")  # in the order an alert goes through them


def is_open(alert: dict) -> bool:
    return alert["level"] != "INFO" and alert["state"] != "CLEARED"


class AlertPanel(QFrame):
    """The Info/Warning/Alarm status window. One row per alert, newest first."""

    COLUMNS = ["Time", "Level", "Rack", "Rule", "Message", "State"]

    def __init__(self, acknowledge: Callable[[int], None]):
        super().__init__(objectName="panel")
        self.acknowledge = acknowledge
        self.alerts: dict[int, dict] = {}
        self.first_cells: dict[int, QTableWidgetItem] = {}  # alert id -> cell that knows its row

        self.filter_box = QComboBox()
        self.filter_box.addItems(["All levels", *LEVELS])
        self.filter_box.currentTextChanged.connect(self.apply_filter)
        self.ack_button = QPushButton("Acknowledge selected")
        self.ack_button.clicked.connect(self.acknowledge_selected)
        clear_button = QPushButton("Clear cleared")
        clear_button.setToolTip("Remove cleared alerts and INFO events from this list. The database keeps them.")
        clear_button.clicked.connect(self.remove_finished)
        self.count_label = QLabel(objectName="muted")

        header = QHBoxLayout()
        header.addWidget(QLabel("Status: Info / Warning / Alarm", objectName="heading"))
        header.addSpacing(12)
        header.addWidget(self.count_label)
        header.addStretch()
        for widget in (self.filter_box, self.ack_button, clear_button):
            header.addWidget(widget)
        self.table = make_table(self.COLUMNS, stretch="Message")
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.table)
        self.update_count()

    def show_alert(self, alert: dict) -> None:
        """Add an alert, or update its row. An older state never replaces a newer one."""
        alert_id = alert["id"]
        known = self.alerts.get(alert_id)
        if known and STATES.index(alert["state"]) < STATES.index(known["state"]):
            return
        if known:
            alert["timestamp"] = known["timestamp"]  # keep the time it was raised
            row = self.first_cells[alert_id].row()
        else:
            row = sum(other > alert_id for other in self.alerts)
            self.table.insertRow(row)
        self.alerts[alert_id] = alert
        texts = [
            local_time(alert["timestamp"]), alert["level"], alert["rack"], alert["rule"], alert["message"],
            "" if alert["level"] == "INFO" else alert["state"],
        ]
        fill_row(self.table, row, texts, alert["level"], level_column=1, faded=alert["state"] == "CLEARED")
        self.first_cells[alert_id] = self.table.item(row, 0)
        self.first_cells[alert_id].setData(Qt.UserRole, alert_id)
        self.table.setRowHidden(row, not self.passes_filter(alert))
        if len(self.alerts) > config.MAX_ALERT_ROWS:
            finished = [i for i, a in self.alerts.items() if not is_open(a)]
            if finished:
                self.remove(min(finished))
        self.update_count()

    def worst_level(self, rack: str) -> str:
        """The most serious open alert of a rack, or OK."""
        levels = [LEVELS.index(a["level"]) for a in self.alerts.values() if a["rack"] == rack and is_open(a)]
        return LEVELS[max(levels)] if levels else "OK"

    def has_open(self, rule: str) -> bool:
        return any(a["rule"] == rule and is_open(a) for a in self.alerts.values())

    def passes_filter(self, alert: dict) -> bool:
        return self.filter_box.currentIndex() == 0 or alert["level"] == self.filter_box.currentText()

    def apply_filter(self) -> None:
        for alert_id, cell in self.first_cells.items():
            self.table.setRowHidden(cell.row(), not self.passes_filter(self.alerts[alert_id]))

    def acknowledge_selected(self) -> None:
        for index in self.table.selectionModel().selectedRows():
            alert = self.alerts[index.data(Qt.UserRole)]
            if not self.table.isRowHidden(index.row()) and is_open(alert) and alert["state"] == "ACTIVE":
                self.acknowledge(alert["id"])

    def remove_finished(self) -> None:
        for alert_id in [i for i, alert in self.alerts.items() if not is_open(alert)]:
            self.remove(alert_id)
        self.update_count()

    def remove(self, alert_id: int) -> None:
        self.table.removeRow(self.first_cells.pop(alert_id).row())
        del self.alerts[alert_id]

    def update_count(self) -> None:
        still_open = [a["level"] for a in self.alerts.values() if is_open(a)]
        self.count_label.setText(f"Open: {still_open.count('ALARM')} alarm, {still_open.count('WARNING')} warning")


class FanPanel(QFrame):
    """Manual fan control for every rack."""

    def __init__(self, send_command: Callable[[str, str], None]):
        super().__init__(objectName="panel")
        self.state_labels: dict[str, QLabel] = {}
        self.buttons: list[QPushButton] = []
        grid = QGridLayout()
        for row, rack in enumerate(config.RACKS):
            self.state_labels[rack] = QLabel("-")
            grid.addWidget(QLabel(rack), row, 0)
            grid.addWidget(self.state_labels[rack], row, 1)
            for column, command in enumerate(("ON", "OFF"), start=2):
                button = QPushButton(command)
                button.clicked.connect(partial(self._clicked, send_command, rack, command))
                self.buttons.append(button)
                grid.addWidget(button, row, column)
        grid.setColumnStretch(1, 1)
        note = QLabel(
            "Manual control wins: a fan switched OFF during an alarm stays OFF until that alarm clears.",
            objectName="muted",
        )
        note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Manual fan control", objectName="heading"))
        layout.addLayout(grid)
        layout.addWidget(note)
        layout.addStretch()

    @staticmethod
    def _clicked(send_command: Callable[[str, str], None], rack: str, command: str, _checked: bool = False) -> None:
        send_command(rack, command)

    def set_enabled(self, enabled: bool) -> None:
        for button in self.buttons:
            button.setEnabled(enabled)


class Dashboard(QMainWindow):
    """Main window. Every handler here runs on the Qt thread, through MqttBridge signals."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("RackWatch Dashboard")
        screen = QApplication.primaryScreen().availableSize()
        self.resize(min(1280, screen.width() - 40), min(860, screen.height() - 60))  # room for the title bar
        self.device_states: dict[str, str] = {}
        self.temps: dict[str, deque[tuple[float, float]]] = {rack: deque() for rack in config.RACKS}

        self.mqtt = MqttBridge("dashboard", [config.topic_all()])
        self.banner = RoomBanner()
        self.tiles = {rack: RackTile(rack) for rack in config.RACKS}
        self.chart = TimeChart()
        self.fans = FanPanel(self.send_fan_command)
        self.alerts = AlertPanel(self.send_ack)
        self.history = HistoryTab()
        self.settings = SettingsTab(self.send_limits)
        self.connection_label = QLabel()
        self._build_layout()

        for rack in config.RACKS:
            self.show_setpoint(rack, config.DEFAULT_SETPOINT)
            self.chart.set_series(rack, [], [])
        self.routes = self._build_routes()
        self.mqtt.message_received.connect(self.handle_message)
        self.mqtt.connection_changed.connect(self.show_connection)
        self.show_connection(False)
        self.refresh_levels()

        self.chart_timer = QTimer(self)
        self.chart_timer.timeout.connect(self.refresh_chart)
        self.chart_timer.start(1000)
        self.refresh_chart()

    def _build_layout(self) -> None:
        tiles = QHBoxLayout()
        for tile in self.tiles.values():
            tiles.addWidget(tile)
        chart_panel = QFrame(objectName="panel")
        chart_layout = QVBoxLayout(chart_panel)
        chart_layout.addWidget(QLabel("Temperature, last 5 minutes (°C)", objectName="heading"))
        chart_layout.addWidget(self.chart)
        middle = QHBoxLayout()
        middle.addWidget(chart_panel, 3)
        middle.addWidget(self.fans, 1)

        live = QWidget()
        layout = QVBoxLayout(live)
        layout.addWidget(self.banner)
        layout.addLayout(tiles)
        layout.addLayout(middle, 1)
        layout.addWidget(self.alerts, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(live, "Live")
        self.tabs.addTab(self.history, "History")
        self.tabs.addTab(self.settings, "Settings")
        self.tabs.currentChanged.connect(self.tab_changed)
        self.setCentralWidget(self.tabs)
        self.statusBar().addWidget(self.connection_label)

    def _build_routes(self) -> dict[str, Callable[[Any], None]]:
        """Map each topic to its handler."""
        routes: dict[str, Callable[[Any], None]] = {
            config.topic_leak(): self.on_leak,
            config.topic_settings_current(): self.settings.show_limits,
        }
        for level in LEVELS:
            routes[config.topic_alert(level)] = self.on_alert
        for rack in config.RACKS:
            routes[config.topic_env(rack)] = partial(self.on_env, rack)
            routes[config.topic_power(rack)] = partial(self.on_power, rack)
            routes[config.topic_setpoint(rack)] = partial(self.on_setpoint, rack)
            routes[config.topic_fan_status(rack)] = partial(self.on_fan_status, rack)
        for device_id in config.DEVICES:
            routes[config.topic_device_status(device_id)] = partial(self.on_device_status, device_id)
        return routes

    # --- MQTT in ------------------------------------------------------------
    def handle_message(self, topic: str, payload: Any, _retained: bool) -> None:
        handler = self.routes.get(topic)
        if handler is None:
            return
        try:
            handler(payload)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            log.warning("Skipped bad message on %s: %r", topic, error)

    def on_env(self, rack: str, payload: dict) -> None:
        temp, hum, when = float(payload["temp"]), float(payload["hum"]), to_epoch(payload["timestamp"])
        self.temps[rack].append((when, temp))
        self.tiles[rack].set_value("temp", f"{temp:.1f} °C")
        self.tiles[rack].set_value("hum", f"{hum:.0f} %")
        self.refresh_chart()

    def on_power(self, rack: str, payload: dict) -> None:
        self.tiles[rack].set_value("watts", f"{float(payload['watts']):.0f} W")

    def on_leak(self, payload: dict) -> None:
        self.banner.set_leak(payload["wet"] is True)

    def on_setpoint(self, rack: str, payload: dict) -> None:
        self.show_setpoint(rack, float(payload["max_temp"]))

    def on_fan_status(self, rack: str, payload: dict) -> None:
        text = f"{payload['state']} ({payload['source']})"
        self.tiles[rack].set_value("fan", text)
        self.fans.state_labels[rack].setText(f"Fan {text}")

    def on_device_status(self, device_id: str, payload: str) -> None:
        if payload not in ("online", "offline"):
            raise ValueError(payload)
        self.device_states[device_id] = payload
        self.refresh_levels()

    def on_alert(self, payload: dict) -> None:
        alert = {key: payload[key] for key in ("id", "level", "rule", "rack", "message", "state", "timestamp")}
        if type(alert["id"]) is not int or alert["level"] not in LEVELS or alert["state"] not in STATES:
            raise ValueError("not a valid alert")
        to_epoch(alert["timestamp"])
        self.alerts.show_alert(alert)
        self.refresh_levels()

    # --- MQTT out -----------------------------------------------------------
    def send_fan_command(self, rack: str, command: str) -> None:
        self.mqtt.publish(config.topic_fan_command(rack), {"command": command, "source": "manual"})

    def send_ack(self, alert_id: int) -> None:
        self.mqtt.publish(config.topic_ack(), {"id": alert_id, "source": "gui"})

    def send_limits(self, limits: Limits) -> None:
        self.mqtt.publish(config.topic_settings_set(), limits)

    # --- Display ------------------------------------------------------------
    def show_connection(self, connected: bool) -> None:
        state, color = ("connected", theme.LEVEL_COLORS["OK"]) if connected else ("disconnected", "#e5626a")
        self.connection_label.setText(f"●  Broker {config.BROKER_HOST}:{config.BROKER_PORT} {state}")
        self.connection_label.setStyleSheet(f"color: {color}; padding: 3px 8px;")
        self.fans.set_enabled(connected)
        self.settings.set_connected(connected)
        self.alerts.ack_button.setEnabled(connected)
        if connected:
            # Give the subscription a moment, then fetch what was published before it
            QTimer.singleShot(1000, self.sync_from_db)

    def show_setpoint(self, rack: str, value: float) -> None:
        self.tiles[rack].set_value("setpoint", f"{value:.1f} °C")
        self.chart.set_target(rack, value)

    def refresh_levels(self) -> None:
        """Color the tiles and the room banner, and show their devices."""
        for place, frame in {**self.tiles, config.ROOM: self.banner}.items():
            states = {}
            for device_id, (device_type, rack) in config.DEVICES.items():
                if rack == place:
                    silent = self.alerts.has_open(f"device_offline:{device_id}")
                    states[device_type] = "offline" if silent else self.device_states.get(device_id, "unknown")
            frame.set_devices(states)
            level = self.alerts.worst_level(place)
            frame.set_level("NONE" if level == "OK" and "online" not in states.values() else level)

    def refresh_chart(self) -> None:
        now = time.time()
        for rack, points in self.temps.items():
            while points and points[0][0] < now - config.CHART_WINDOW_SECS:
                points.popleft()
            self.chart.set_series(rack, [t for t, _ in points], [v for _, v in points])
        self.chart.fit(now - config.CHART_WINDOW_SECS, now)

    # --- Database (read-only) -----------------------------------------------
    def sync_from_db(self) -> None:
        """Load what this window missed: open alerts and the last minutes of readings."""
        now = datetime.now(timezone.utc)
        limits = [
            moment.isoformat(timespec="milliseconds")
            for moment in (now - timedelta(seconds=config.CHART_WINDOW_SECS), now)
        ]
        shown_open = [alert_id for alert_id, alert in self.alerts.alerts.items() if is_open(alert)]
        try:
            with closing(db_helper.connect(read_only=True)) as conn:
                # Alerts shown as open may have been acknowledged or cleared while we were offline
                rows = db_helper.query_alerts_by_id(conn, shown_open) + db_helper.query_open_alerts(conn)
                readings = {rack: db_helper.query_readings(conn, rack, "temp", *limits) for rack in config.RACKS}
        except sqlite3.Error as error:
            log.info("Database not available yet: %s", error)
            return
        for row in rows:
            self.alerts.show_alert({**dict(row), "timestamp": row["created_at"]})
        for rack, points in readings.items():
            merged = {to_epoch(point["timestamp"]): point["value"] for point in points}
            merged.update(self.temps[rack])
            self.temps[rack] = deque(sorted(merged.items()))
        self.refresh_levels()
        self.refresh_chart()

    def tab_changed(self) -> None:
        if self.tabs.currentWidget() is self.history:
            self.history.reload()

    def closeEvent(self, event) -> None:
        self.mqtt.stop()
        super().closeEvent(event)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLE)
    window = Dashboard()
    window.show()
    window.mqtt.start()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
