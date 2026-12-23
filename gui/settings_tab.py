"""Settings tab: change the limits of the rules while the system runs."""
from typing import Callable, Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QAbstractSpinBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from common.limits import Limits, check_limits, default_limits
from config import config
from gui import theme

ANSWER_TIMEOUT_MS = 3000


class SettingsTab(QWidget):
    """Edits a copy of the limits. They count only once the data manager confirms them."""

    def __init__(self, send_limits: Callable[[Limits], None]):
        super().__init__()
        self.send_limits = send_limits
        self.current: Optional[Limits] = None  # as confirmed by the data manager
        self.sent: Optional[Limits] = None  # waiting for confirmation
        self.connected = False

        self.boxes: dict[str, QDoubleSpinBox] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(10)
        for column, caption in enumerate(("Limit", "Value", "Default", "Details")):
            grid.addWidget(QLabel(caption, objectName="muted"), 0, column)
        for row, (name, spec) in enumerate(config.LIMITS.items(), start=1):
            box = QDoubleSpinBox(minimum=spec.low, maximum=spec.high, singleStep=spec.step, value=spec.default)
            box.setDecimals(1 if spec.step < 1 else 0)
            box.setSuffix(f" {spec.unit}")
            box.setButtonSymbols(QAbstractSpinBox.PlusMinus)
            box.setMinimumWidth(130)
            box.setAccessibleName(spec.label)
            box.valueChanged.connect(self.edited)
            self.boxes[name] = box
            grid.addWidget(QLabel(spec.label), row, 0)
            grid.addWidget(box, row, 1)
            grid.addWidget(QLabel(f"{spec.default:g} {spec.unit}"), row, 2)
            grid.addWidget(QLabel(f"{spec.note}. Allowed: {spec.low:g} to {spec.high:g}", objectName="muted"), row, 3)
        grid.setColumnStretch(3, 1)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self.save)
        self.undo_button = QPushButton("Undo changes")
        self.undo_button.clicked.connect(self.undo)
        self.defaults_button = QPushButton("Fill in defaults")
        self.defaults_button.clicked.connect(lambda: self.fill(default_limits()))
        self.status = QLabel()
        buttons = QHBoxLayout()
        for widget in (self.save_button, self.undo_button, self.defaults_button):
            buttons.addWidget(widget)
        buttons.addSpacing(12)
        buttons.addWidget(self.status, 1)

        note = QLabel(
            "New limits apply to the next reading and are kept after a restart. "
            "The temperature setpoint of each rack is set with the knob.",
            objectName="muted",
        )
        note.setWordWrap(True)
        panel = QFrame(objectName="panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 14, 18, 14)
        panel_layout.setSpacing(12)
        panel_layout.addWidget(QLabel("Limits for warnings, alarms and cooling", objectName="heading"))
        panel_layout.addWidget(note)
        panel_layout.addLayout(grid)
        panel_layout.addLayout(buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(panel, 0, Qt.AlignTop)

        self.answer_timer = QTimer(self, singleShot=True, interval=ANSWER_TIMEOUT_MS)
        self.answer_timer.timeout.connect(self.no_answer)
        self.refresh()

    # --- Values -------------------------------------------------------------
    def values(self) -> Limits:
        return {name: box.value() for name, box in self.boxes.items()}

    def fill(self, limits: Limits) -> None:
        for name, box in self.boxes.items():
            box.blockSignals(True)
            box.setValue(limits[name])
            box.blockSignals(False)
        self.edited()

    def has_changes(self) -> bool:
        return self.current is not None and self.values() != self.current

    # --- User actions -------------------------------------------------------
    def edited(self) -> None:
        self.show_status("Not saved yet" if self.has_changes() else "")
        self.refresh()

    def undo(self) -> None:
        if self.current:
            self.fill(self.current)

    def save(self) -> None:
        try:
            limits = check_limits(self.values())
        except ValueError as error:
            self.show_status(str(error), error=True)
            return
        self.sent = limits
        self.answer_timer.start()
        self.show_status("Saving...")
        self.refresh()
        self.send_limits(limits)

    # --- Data manager -------------------------------------------------------
    def show_limits(self, payload: dict) -> None:
        """Take over the limits in use, but never overwrite something being edited."""
        limits = check_limits({key: value for key, value in payload.items() if key != "timestamp"})
        was_edited = self.has_changes()
        saved = self.sent == limits
        self.current = limits
        if saved:
            self.sent = None
            self.answer_timer.stop()
        if not was_edited:
            self.fill(limits)
        if saved and not self.has_changes():
            self.show_status("Saved")
        elif not saved and self.sent is None and self.has_changes():
            self.show_status("Not saved yet")
        self.refresh()

    def no_answer(self) -> None:
        self.sent = None
        self.show_status("No answer from the data manager. Is it running? The limits were not saved.", error=True)
        self.refresh()

    def set_connected(self, connected: bool) -> None:
        self.connected = connected
        self.refresh()

    # --- Display ------------------------------------------------------------
    def refresh(self) -> None:
        """Allow editing only when the limits in use are known and can be changed."""
        ready = self.connected and self.current is not None and self.sent is None
        for box in self.boxes.values():
            box.setEnabled(ready)
        self.defaults_button.setEnabled(ready)
        self.save_button.setEnabled(ready and self.has_changes())
        self.undo_button.setEnabled(ready and self.has_changes())
        if self.current is None:
            self.show_status("Waiting for the data manager")

    def show_status(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {'#ff8a8f' if error else theme.TEXT};")
