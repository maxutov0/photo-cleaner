"""SQLite storage: scan results and the move journal."""

import sqlite3

from .paths import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  root TEXT NOT NULL,
  kind TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL,
  mode TEXT NOT NULL DEFAULT '',
  grp TEXT NOT NULL,
  checked INTEGER NOT NULL DEFAULT 0,
  score REAL NOT NULL DEFAULT 0,
  reason TEXT NOT NULL DEFAULT '',
  width INTEGER,
  height INTEGER,
  state TEXT NOT NULL DEFAULT 'present'
);
CREATE INDEX IF NOT EXISTS files_group ON files (state, grp, score DESC, id);
CREATE TABLE IF NOT EXISTS moves (
  id INTEGER PRIMARY KEY,
  batch INTEGER NOT NULL,
  file_id INTEGER NOT NULL REFERENCES files (id),
  src TEXT NOT NULL,
  dst TEXT NOT NULL,
  state TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS moves_state ON moves (state, batch);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    # A planned move must be on disk before the file itself is renamed.
    con.execute("PRAGMA synchronous=FULL")
    return con


def init() -> None:
    con = connect()
    con.executescript(SCHEMA)
    con.close()
