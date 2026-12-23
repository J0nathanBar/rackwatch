"""History tab: readings and alerts from SQLite, opened read-only."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

from PyQt5.QtCore import QDateTime
from PyQt5.QtWidgets import QComboBox, QDateTimeEdit, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from config import config
from database import db_helper
from gui.widgets import TimeChart, fill_row, local_time, make_table, to_epoch

ALL_RACKS = "All racks"
CUSTOM = "Custom range"
RANGES = {
    "Last 15 minutes": timedelta(minutes=15),
    "Last hour": timedelta(hours=1),
    "Last 24 hours": timedelta(days=1),
    "Last 7 days": timedelta(days=7),
}
RACK_METRICS = {"Temperature": ("temp", "°C"), "Humidity": ("hum", "%"), "Power": ("watts", "W")}
ROOM_METRICS = {"Leak (1 = wet)": ("leak", "")}
COLUMNS = ["Time", "Level", "Rack", "Rule", "Message", "State", "Acknowledged", "By", "Cleared"]


class HistoryTab(QWidget):
    def __init__(self):
        super().__init__()
        self.rack_box = QComboBox()
        self.rack_box.addItems([ALL_RACKS, *config.RACKS, config.ROOM])
        self.metric_box = QComboBox()
        self.range_box = QComboBox()
        self.range_box.addItems([*RANGES, CUSTOM])
        now = QDateTime.currentDateTime()
        self.start_edit = QDateTimeEdit(now.addSecs(-3600), calendarPopup=True, displayFormat="yyyy-MM-dd HH:mm")
        self.end_edit = QDateTimeEdit(now, calendarPopup=True, displayFormat="yyyy-MM-dd HH:mm")
        refresh_button = QPushButton("Refresh")
        self.summary = QLabel(objectName="muted")

        filters = QHBoxLayout()
        for caption, widget in (
            ("Time", self.range_box), ("From", self.start_edit), ("To", self.end_edit),
            ("Rack", self.rack_box), ("Reading", self.metric_box),
        ):
            filters.addWidget(QLabel(caption))
            filters.addWidget(widget)
            filters.addSpacing(8)
        filters.addWidget(refresh_button)
        filters.addStretch()
        filters.addWidget(self.summary)

        self.chart = TimeChart()
        self.table = make_table(COLUMNS, stretch="Message")
        layout = QVBoxLayout(self)
        layout.addLayout(filters)
        layout.addWidget(self.chart, 1)
        layout.addWidget(QLabel("Alert history", objectName="heading"))
        layout.addWidget(self.table, 1)

        self.fill_metrics()
        self.enable_custom_range()
        # "activated" fires only for the user, so filling a box does not reload the data
        self.rack_box.activated.connect(self.rack_chosen)
        self.range_box.activated.connect(self.range_chosen)
        self.metric_box.activated.connect(self.reload)
        self.start_edit.editingFinished.connect(self.reload)
        self.end_edit.editingFinished.connect(self.reload)
        refresh_button.clicked.connect(self.reload)

    # --- Filters ------------------------------------------------------------
    def fill_metrics(self) -> None:
        """Offer the readings that exist for the chosen rack, or for the room."""
        self.metrics = ROOM_METRICS if self.rack_box.currentText() == config.ROOM else RACK_METRICS
        current = self.metric_box.currentText()
        self.metric_box.clear()
        self.metric_box.addItems(self.metrics)
        self.metric_box.setCurrentIndex(max(0, self.metric_box.findText(current)))

    def enable_custom_range(self) -> None:
        custom = self.range_box.currentText() == CUSTOM
        self.start_edit.setEnabled(custom)
        self.end_edit.setEnabled(custom)

    def rack_chosen(self) -> None:
        self.fill_metrics()
        self.reload()

    def range_chosen(self) -> None:
        self.enable_custom_range()
        self.reload()

    def time_range(self) -> tuple[datetime, datetime]:
        """The chosen range in UTC."""
        preset = RANGES.get(self.range_box.currentText())
        if preset:
            end = datetime.now(timezone.utc)
            return end - preset, end
        start, end = (
            edit.dateTime().toPyDateTime().astimezone(timezone.utc) for edit in (self.start_edit, self.end_edit)
        )
        return start, end + timedelta(minutes=1)  # include the whole last minute

    # --- Data ---------------------------------------------------------------
    def reload(self) -> None:
        """Read the chosen range from the DB and redraw the chart and the table."""
        start, end = self.time_range()
        if start >= end:
            self.summary.setText("The start must be before the end")
            return
        choice = self.rack_box.currentText()
        racks = config.RACKS if choice == ALL_RACKS else [choice]
        metric, unit = self.metrics[self.metric_box.currentText()]
        limits = [moment.isoformat(timespec="milliseconds") for moment in (start, end)]
        try:
            with closing(db_helper.connect(read_only=True)) as conn:
                readings = {rack: db_helper.query_readings(conn, rack, metric, *limits) for rack in racks}
                alerts = db_helper.query_alerts(conn, None if choice == ALL_RACKS else choice, *limits)
        except sqlite3.Error as error:
            self.summary.setText(f"No history available ({error})")
            return

        self.chart.clear_series()
        self.chart.set_unit(unit)
        for rack, rows in readings.items():
            self.chart.set_series(rack, [to_epoch(r["timestamp"]) for r in rows], [r["value"] for r in rows])
        self.chart.fit(start.timestamp(), end.timestamp())
        self.show_alerts(alerts)
        count = sum(len(rows) for rows in readings.values())
        self.summary.setText(f"{count} readings, {len(alerts)} alerts")

    def show_alerts(self, alerts: list[sqlite3.Row]) -> None:
        self.table.setRowCount(0)
        self.table.setRowCount(len(alerts))
        for row, alert in enumerate(alerts):
            texts = [
                local_time(alert["created_at"], with_date=True), alert["level"], alert["rack"], alert["rule"],
                alert["message"], "" if alert["level"] == "INFO" else alert["state"],
                local_time(alert["acked_at"]), alert["acked_by"] or "", local_time(alert["cleared_at"]),
            ]
            fill_row(self.table, row, texts, alert["level"], level_column=1, faded=alert["state"] == "CLEARED")
