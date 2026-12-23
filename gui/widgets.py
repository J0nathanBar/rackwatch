"""Building blocks of the dashboard: tiles, time chart and alert table.

None of them knows about MQTT. The main window calls them on the Qt thread.
"""
from datetime import datetime
from typing import Optional

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QBrush, QColor, QFont
from PyQt5.QtWidgets import (
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QSizePolicy, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from config import config
from gui import theme

# A pause longer than this is drawn as a gap instead of a straight line
GAP_SECS = 5 * config.SENSOR_INTERVAL


def to_epoch(iso_time: str) -> float:
    return datetime.fromisoformat(iso_time).timestamp()


def local_time(iso_time: Optional[str], with_date: bool = False) -> str:
    """A UTC ISO timestamp as local time for display."""
    if not iso_time:
        return ""
    return datetime.fromisoformat(iso_time).astimezone().strftime("%Y-%m-%d %H:%M:%S" if with_date else "%H:%M:%S")


def rack_color(rack: str) -> str:
    """Each rack keeps its color everywhere, whatever is filtered out."""
    return theme.SERIES[config.RACKS.index(rack) % len(theme.SERIES)] if rack in config.RACKS else theme.SERIES[0]


class StatusFrame(QFrame):
    """A frame colored by the worst open alert of its rack or room."""

    LABELS = {"NONE": "WAITING", "OK": "OK", "WARNING": "WARNING", "ALARM": "ALARM"}

    def __init__(self, title: str):
        super().__init__(objectName="tile")
        self.title_label = QLabel(title, objectName="heading")
        self.level_label = QLabel()
        self.device_label = QLabel()
        self.device_label.setTextFormat(Qt.RichText)
        self.set_level("NONE")

    def set_level(self, level: str) -> None:
        self.level = level
        color, background = theme.LEVEL_COLORS[level], theme.TILE_BACKGROUNDS[level]
        self.level_label.setText(self.LABELS[level])
        self.level_label.setStyleSheet(f"color: {theme.TEXT}; font-weight: 700;")
        self.setStyleSheet(
            f"QFrame#tile {{ background: {background}; border: 2px solid {color}; border-radius: 8px; }}"
        )

    def set_devices(self, states: dict[str, str]) -> None:
        """Show each device as name plus online/offline. The names come from config."""
        parts = []
        for name, state in states.items():
            mark = {"online": "●", "offline": "✕"}.get(state, "○")
            weight = "700" if state == "offline" else "400"
            parts.append(f'<span style="font-weight:{weight}">{mark} {name} {state}</span>')
        self.device_label.setText("&nbsp;&nbsp; ".join(parts))


class RackTile(StatusFrame):
    """Live values of one rack."""

    FIELDS = {"temp": "Temperature", "hum": "Humidity", "watts": "Power", "setpoint": "Setpoint", "fan": "Fan"}

    def __init__(self, rack: str):
        super().__init__(rack)
        self.values: dict[str, QLabel] = {}
        header = QHBoxLayout()
        header.addWidget(self.title_label)
        header.addStretch()
        header.addWidget(self.level_label)
        grid = QGridLayout()
        for column, (key, caption) in enumerate(self.FIELDS.items()):
            grid.addWidget(QLabel(caption, objectName="muted"), 0, column)
            self.values[key] = QLabel("-")
            self.values[key].setStyleSheet("font-size: 21px; font-weight: 600;")
            grid.addWidget(self.values[key], 1, column)
            grid.setColumnStretch(column, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addLayout(grid)
        layout.addWidget(self.device_label)

    def set_value(self, key: str, text: str) -> None:
        self.values[key].setText(text)


class RoomBanner(StatusFrame):
    """State of the devices that serve the whole room."""

    def __init__(self):
        super().__init__("Room")
        self.leak_label = QLabel("Floor: -")
        layout = QHBoxLayout(self)
        for widget in (self.title_label, self.leak_label, self.device_label):
            layout.addWidget(widget)
            layout.addSpacing(18)
        layout.addStretch()
        layout.addWidget(self.level_label)

    def set_leak(self, wet: bool) -> None:
        self.leak_label.setText("Floor: WATER DETECTED" if wet else "Floor: dry")


class TimeChart(QWidget):
    """Line chart over time with a legend and a crosshair that reads out all series."""

    HINT = "Hover to read values"

    def __init__(self, unit: str = "°C"):
        super().__init__()
        self.unit = unit
        self.series: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.curves: dict[str, pg.PlotDataItem] = {}
        self.targets: dict[str, pg.InfiniteLine] = {}

        self.legend = QLabel()
        self.legend.setTextFormat(Qt.RichText)
        self.readout = QLabel(self.HINT, objectName="muted")
        header = QHBoxLayout()
        header.addWidget(self.legend)
        header.addStretch()
        header.addWidget(self.readout)

        self.plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem()}, background=theme.SURFACE)
        self.plot.setMenuEnabled(False)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.hideButtons()
        self.plot.showGrid(x=False, y=True, alpha=0.15)
        self.plot.getAxis("left").enableAutoSIPrefix(False)
        for side in ("left", "bottom"):
            self.plot.getAxis(side).setPen(pg.mkPen("#46516a"))
            self.plot.getAxis(side).setTextPen(theme.MUTED)
            self.plot.getAxis(side).setStyle(tickFont=QFont("Segoe UI", 9))
        self.plot.setAntialiasing(True)
        self.plot.setMinimumHeight(140)
        self.plot.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)  # leave room for the table
        self.crosshair = pg.InfiniteLine(angle=90, pen=pg.mkPen(theme.MUTED, width=1))
        self.crosshair.hide()
        self.plot.addItem(self.crosshair, ignoreBounds=True)
        self.plot.scene().sigMouseMoved.connect(self.show_readout)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        layout.addWidget(self.plot, 1)

    def set_unit(self, unit: str) -> None:
        self.unit = unit

    def set_series(self, rack: str, times: list[float], values: list[float]) -> None:
        """Draw one rack's readings, leaving gaps where data is missing."""
        x, y = np.array(times, dtype=float), np.array(values, dtype=float)
        self.series[rack] = (x, y)
        if rack not in self.curves:
            pen = pg.mkPen(rack_color(rack), width=2)
            self.curves[rack] = self.plot.plot(
                pen=pen, connect="finite", autoDownsample=True, downsampleMethod="peak"
            )
            self.update_legend()
        gaps = np.flatnonzero(np.diff(x) > GAP_SECS) + 1
        self.curves[rack].setData(np.insert(x, gaps, x[gaps]), np.insert(y, gaps, np.nan))

    def set_target(self, rack: str, value: float) -> None:
        """Show a rack's setpoint as a dashed line in the rack's color."""
        if rack not in self.targets:
            index = config.RACKS.index(rack)
            pen = pg.mkPen(rack_color(rack), width=2)
            # The gaps leave room for the dashes of the other racks, so equal setpoints
            # interleave instead of hiding each other
            pen.setCapStyle(Qt.FlatCap)
            pen.setDashPattern([5, 5 * max(1, len(config.RACKS) - 1)])
            pen.setDashOffset(-5 * index)
            self.targets[rack] = pg.InfiniteLine(angle=0, pen=pen)
            self.plot.addItem(self.targets[rack], ignoreBounds=True)
            self.update_legend()
        self.targets[rack].setValue(value)

    def clear_series(self) -> None:
        for curve in self.curves.values():
            self.plot.removeItem(curve)
        self.curves.clear()
        self.series.clear()
        self.update_legend()

    def update_legend(self) -> None:
        parts = [f'<span style="color:{rack_color(rack)}">━━</span> {rack}' for rack in self.curves]
        if self.targets:
            parts.append(f'<span style="color:{theme.MUTED}">╍╍</span> setpoint of the same color')
        self.legend.setText("&nbsp;&nbsp;&nbsp; ".join(parts))

    def fit(self, start: float, end: float) -> None:
        """Show this time range, with a value range that includes the setpoints."""
        self.plot.setXRange(start, end, padding=0)
        shown = [y[(x >= start) & (x <= end)] for x, y in self.series.values()]
        values = np.concatenate([*shown, [line.value() for line in self.targets.values()]])
        if len(values):
            margin = max(1.0, 0.08 * float(values.max() - values.min()))
            self.plot.setYRange(float(values.min()) - margin, float(values.max()) + margin, padding=0)

    def show_readout(self, position) -> None:
        """Snap to the reading nearest to the pointer and list every series there."""
        view = self.plot.getPlotItem().vb
        nearest = []
        if view.sceneBoundingRect().contains(position):
            x = view.mapSceneToView(position).x()
            for rack, (times, values) in self.series.items():
                if len(times):
                    index = int(np.abs(times - x).argmin())
                    nearest.append((abs(times[index] - x), times[index], rack, values[index]))
        if not nearest:
            self.crosshair.hide()
            self.readout.setText(self.HINT)
            return
        time = min(nearest)[1]
        texts = [f"{rack} {value:.1f} {self.unit}" for _, t, rack, value in nearest if abs(t - time) <= GAP_SECS]
        self.crosshair.setValue(time)
        self.crosshair.show()
        self.readout.setText(f"{datetime.fromtimestamp(time):%H:%M:%S}   " + "   ".join(texts))


def make_table(columns: list[str], stretch: str) -> QTableWidget:
    """A read-only table that selects whole rows."""
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.verticalHeader().setDefaultSectionSize(26)
    header = table.horizontalHeader()
    header.setHighlightSections(False)
    header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setSectionResizeMode(columns.index(stretch), QHeaderView.Stretch)
    return table


def fill_row(table: QTableWidget, row: int, texts: list[str], level: str, level_column: int, faded: bool) -> None:
    """Write one alert row. The level cell carries the color; a cleared alert is faded."""
    for column, text in enumerate(texts):
        item = table.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            table.setItem(row, column, item)
        item.setText(text)
        item.setToolTip(text)
        item.setForeground(QBrush(QColor(theme.MUTED if faded else theme.TEXT)))
    color = QColor(theme.LEVEL_COLORS[level])
    cell = table.item(row, level_column)
    if faded:
        cell.setForeground(QBrush(color))
        cell.setBackground(QBrush())
    else:
        cell.setBackground(QBrush(color))
        cell.setForeground(QBrush(QColor("#0b0b0b" if level == "WARNING" else "#ffffff")))
