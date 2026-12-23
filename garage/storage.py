"""SQLite storage: append-only events + derived visits."""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,                 -- UTC ISO-8601
  direction TEXT NOT NULL CHECK (direction IN ('entry','exit')),
  plate TEXT,
  confidence REAL,
  needs_review INTEGER NOT NULL DEFAULT 0,
  vehicle_type TEXT,
  snapshot_path TEXT,
  plate_crop_path TEXT,
  source TEXT NOT NULL DEFAULT 'camera',   -- camera | upload
  camera_id TEXT,
  visit_id INTEGER
);
CREATE TABLE IF NOT EXISTS visits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plate TEXT,
  confidence REAL,
  needs_review INTEGER NOT NULL DEFAULT 0,
  vehicle_type TEXT,
  status TEXT NOT NULL DEFAULT 'open',     -- open | closed | stale | orphan_exit
  entry_time TEXT, entry_snapshot TEXT, entry_plate_crop TEXT,
  exit_time TEXT,  exit_snapshot TEXT,  exit_plate_crop TEXT,
  source TEXT NOT NULL DEFAULT 'camera'
);
CREATE TABLE IF NOT EXISTS cameras (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  rtsp_url TEXT NOT NULL,
  direction TEXT NOT NULL DEFAULT 'entry' CHECK (direction IN ('entry','exit')),
  detect INTEGER NOT NULL DEFAULT 0,       -- 1 = run plate detection on this camera
  created TEXT
);
CREATE INDEX IF NOT EXISTS idx_visits_plate_status ON visits(plate, status);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    if str(db_path) != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn
