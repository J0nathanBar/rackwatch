"""SQLite storage. The data manager writes; the dashboard opens it read-only."""
import sqlite3
from pathlib import Path
from typing import Optional

from config import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor_readings (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    device_id TEXT NOT NULL,
    rack      TEXT NOT NULL,
    metric    TEXT NOT NULL,
    value     REAL NOT NULL,
    unit      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readings
    ON sensor_readings (rack, metric, timestamp);

CREATE TABLE IF NOT EXISTS actuator_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    device_id TEXT NOT NULL,
    rack      TEXT NOT NULL,
    state     TEXT NOT NULL,
    source    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id         INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    level      TEXT NOT NULL,
    rule       TEXT NOT NULL,
    rack       TEXT NOT NULL,
    message    TEXT NOT NULL,
    state      TEXT NOT NULL,
    acked_at   TEXT,
    acked_by   TEXT,
    cleared_at TEXT
);

CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    type      TEXT NOT NULL,
    rack      TEXT NOT NULL,
    status    TEXT NOT NULL,
    last_seen TEXT
);

-- Only limits that differ from the defaults in config.py
CREATE TABLE IF NOT EXISTS settings (
    name       TEXT PRIMARY KEY,
    value      REAL NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def connect(path: Optional[Path] = None, read_only: bool = False) -> sqlite3.Connection:
    """Open the database. A read-only open fails if the file does not exist yet."""
    path = Path(path or config.DB_PATH)
    if read_only:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    else:
        # isolation_level=None: every statement is committed immediately
        conn = sqlite3.connect(path, timeout=5, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create the tables and index if they are missing."""
    conn.executescript(SCHEMA)


def insert_reading(
    conn: sqlite3.Connection, timestamp: str, device_id: str, rack: str, metric: str, value: float, unit: str
) -> None:
    conn.execute(
        "INSERT INTO sensor_readings (timestamp, device_id, rack, metric, value, unit) VALUES (?, ?, ?, ?, ?, ?)",
        (timestamp, device_id, rack, metric, value, unit),
    )


def insert_actuator_change(
    conn: sqlite3.Connection, timestamp: str, device_id: str, rack: str, state: str, source: str
) -> bool:
    """Log a new actuator state. Returns False if it equals the last logged one."""
    last = conn.execute(
        "SELECT state, source FROM actuator_log WHERE device_id = ? AND rack = ? ORDER BY id DESC LIMIT 1",
        (device_id, rack),
    ).fetchone()
    if last and (last["state"], last["source"]) == (state, source):
        return False
    conn.execute(
        "INSERT INTO actuator_log (timestamp, device_id, rack, state, source) VALUES (?, ?, ?, ?, ?)",
        (timestamp, device_id, rack, state, source),
    )
    return True


def upsert_device(
    conn: sqlite3.Connection, device_id: str, device_type: str, rack: str, status: str, last_seen: Optional[str]
) -> None:
    """Store a device's status. last_seen=None keeps the stored time."""
    conn.execute(
        """INSERT INTO devices (device_id, type, rack, status, last_seen) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT (device_id) DO UPDATE SET
               status = excluded.status,
               last_seen = COALESCE(excluded.last_seen, last_seen)""",
        (device_id, device_type, rack, status, last_seen),
    )


def insert_alert(
    conn: sqlite3.Connection, alert_id: int, created_at: str, level: str, rule: str, rack: str, message: str, state: str
) -> None:
    conn.execute(
        "INSERT INTO alerts (id, created_at, level, rule, rack, message, state) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (alert_id, created_at, level, rule, rack, message, state),
    )


def mark_alert_acked(conn: sqlite3.Connection, alert_id: int, acked_at: str, acked_by: str) -> None:
    conn.execute(
        "UPDATE alerts SET state = 'ACKED', acked_at = ?, acked_by = ? WHERE id = ?", (acked_at, acked_by, alert_id)
    )


def mark_alert_cleared(conn: sqlite3.Connection, alert_id: int, cleared_at: str) -> None:
    conn.execute("UPDATE alerts SET state = 'CLEARED', cleared_at = ? WHERE id = ?", (cleared_at, alert_id))


def replace_settings(conn: sqlite3.Connection, values: dict[str, float], updated_at: str) -> None:
    """Store exactly these settings, all or nothing. An unchanged value keeps its time."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        stored = query_settings(conn)
        for name in stored.keys() - values.keys():
            conn.execute("DELETE FROM settings WHERE name = ?", (name,))
        for name, value in values.items():
            if stored.get(name) != value:
                conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?, ?)", (name, value, updated_at))
        conn.execute("COMMIT")
    except sqlite3.Error:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def query_settings(conn: sqlite3.Connection) -> dict[str, float]:
    return {row["name"]: row["value"] for row in conn.execute("SELECT name, value FROM settings")}


def query_open_alerts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Warnings and alarms that are not cleared yet, oldest first."""
    return conn.execute(
        "SELECT * FROM alerts WHERE level != 'INFO' AND state != 'CLEARED' ORDER BY id"
    ).fetchall()


def query_alerts(conn: sqlite3.Connection, rack: Optional[str], start: str, end: str) -> list[sqlite3.Row]:
    """Alerts raised between two UTC ISO timestamps, newest first. rack=None means everywhere."""
    return conn.execute(
        "SELECT * FROM alerts WHERE (? IS NULL OR rack = ?) AND created_at BETWEEN ? AND ? ORDER BY id DESC",
        (rack, rack, start, end),
    ).fetchall()


def query_alerts_by_id(conn: sqlite3.Connection, alert_ids: list[int]) -> list[sqlite3.Row]:
    marks = ",".join("?" * len(alert_ids))
    return conn.execute(f"SELECT * FROM alerts WHERE id IN ({marks})", alert_ids).fetchall()


def query_next_alert_id(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM alerts").fetchone()[0]


def query_readings(
    conn: sqlite3.Connection, rack: str, metric: str, start: str, end: str
) -> list[sqlite3.Row]:
    """Readings of one metric between two UTC ISO timestamps, oldest first."""
    return conn.execute(
        """SELECT timestamp, value FROM sensor_readings
           WHERE rack = ? AND metric = ? AND timestamp BETWEEN ? AND ? ORDER BY timestamp""",
        (rack, metric, start, end),
    ).fetchall()
