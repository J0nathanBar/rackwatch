"""Colors and the one stylesheet of the dashboard."""

SURFACE = "#1e2430"
TEXT = "#e6e9ef"
MUTED = "#9aa4b6"

# Line colors, assigned to racks in the order of config.RACKS. Checked for
# color-blind separation and contrast on SURFACE.
SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b"]

# Alert level -> color. OK and NONE are used by tiles without an open alert.
LEVEL_COLORS = {"NONE": "#6b7689", "OK": "#0aac23", "INFO": "#4a90d9", "WARNING": "#fbb315", "ALARM": "#dc3c3d"}
TILE_BACKGROUNDS = {"NONE": "#262d3b", "OK": "#16402a", "WARNING": "#5c4410", "ALARM": "#6b1f26"}

STYLE = f"""
QWidget {{ background: #151a23; color: {TEXT}; font-family: "Segoe UI", sans-serif; font-size: 13px; }}
QLabel {{ background: transparent; }}
QLabel#heading {{ font-size: 15px; font-weight: 600; }}
QLabel#muted {{ color: {MUTED}; }}
QFrame#panel {{ background: {SURFACE}; border-radius: 8px; }}
QFrame#panel QWidget {{ background: {SURFACE}; }}
QFrame#panel QLabel {{ background: transparent; }}
QFrame#panel QPushButton, QPushButton {{
    background: #313a4b; border: 1px solid #46516a; border-radius: 5px; padding: 6px 12px; }}
QFrame#panel QPushButton:hover, QPushButton:hover {{ background: #3c475c; }}
QFrame#panel QPushButton:disabled, QPushButton:disabled {{ color: #6b7689; background: #242b38; }}
QComboBox, QDateTimeEdit, QFrame#panel QDoubleSpinBox {{ background: #262d3b; border: 1px solid #46516a; border-radius: 5px; padding: 4px 8px; }}
QDateTimeEdit:disabled, QFrame#panel QDoubleSpinBox:disabled {{ color: #6b7689; }}
QTableWidget {{ background: {SURFACE}; alternate-background-color: #232a38; gridline-color: #2c3546;
    border: none; selection-background-color: #34507d; selection-color: {TEXT}; }}
QHeaderView::section {{ background: #262d3b; color: {MUTED}; border: none; padding: 6px; }}
QTableCornerButton::section {{ background: #262d3b; border: none; }}
QTableWidget::item {{ padding: 0 6px; }}
QScrollBar:vertical {{ background: {SURFACE}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #46516a; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: #1a202b; color: {MUTED}; padding: 8px 22px; }}
QTabBar::tab:selected {{ background: {SURFACE}; color: {TEXT}; border-bottom: 2px solid #338ced; }}
"""
