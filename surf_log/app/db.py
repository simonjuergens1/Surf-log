"""SQLite storage for spots, sessions and sent alerts.

Plain sqlite3 so the same file can later back a standalone website.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

DB_PATH = os.environ.get("SURF_DB", "/data/surf.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS spots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    lat         REAL NOT NULL,
    lon         REAL NOT NULL,
    region      TEXT,              -- z. B. Nordsee / Ostsee
    notes       TEXT,
    slug        TEXT UNIQUE,       -- id aus spots.yaml
    drive_min   INTEGER,           -- Fahrzeit ab Hamburg
    profile_json TEXT,             -- swell_dir, wind_offshore, wind_ok, min_wave_m, ...
    favorite    INTEGER NOT NULL DEFAULT 0,
    country     TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    spot_id     INTEGER NOT NULL REFERENCES spots(id) ON DELETE CASCADE,
    start       TEXT NOT NULL,     -- lokale Zeit Europe/Berlin, ISO 'YYYY-MM-DDTHH:MM'
    end         TEXT NOT NULL,
    rating      INTEGER CHECK (rating BETWEEN 1 AND 5),
    board       TEXT,
    notes       TEXT,
    -- gemittelte Bedingungen im Sessionfenster (aus Open-Meteo)
    wave_height       REAL,
    wave_period       REAL,
    wave_direction    REAL,
    swell_height      REAL,
    swell_period      REAL,
    swell_direction   REAL,
    wind_wave_height  REAL,
    wind_speed        REAL,        -- Knoten
    wind_gusts        REAL,        -- Knoten
    wind_direction    REAL,
    sea_level         REAL,        -- m ueber MSL, inkl. Gezeit (an Kueste grob)
    sea_level_trend   TEXT,        -- steigend / fallend / gleich
    water_temp        REAL,
    air_temp          REAL,
    conditions_json   TEXT,        -- stuendliche Rohdaten
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS photos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
    spot_id     INTEGER REFERENCES spots(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- eigene Erfahrungen / Notizen zu einem Spot (europaweit)
CREATE TABLE IF NOT EXISTS spot_notes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    spot_id     INTEGER NOT NULL REFERENCES spots(id) ON DELETE CASCADE,
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS alerts_sent (
    spot_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,
    score       REAL NOT NULL,
    sent_at     TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (spot_id, day)
);
"""

CONDITION_FIELDS = [
    "wave_height", "wave_period", "wave_direction",
    "swell_height", "swell_period", "swell_direction",
    "wind_wave_height", "wind_speed", "wind_gusts", "wind_direction",
    "sea_level", "sea_level_trend", "water_temp", "air_temp",
]


def connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    con = connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()


# columns added after v0.2 (ALTER TABLE for existing databases)
MIGRATIONS = {
    "spots": {"favorite": "INTEGER NOT NULL DEFAULT 0", "country": "TEXT"},
}


def init() -> None:
    with tx() as con:
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if have:  # table exists already
                for col, decl in cols.items():
                    if col not in have:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        con.executescript(SCHEMA)


def meta_get(key: str) -> str | None:
    r = row("SELECT value FROM meta WHERE key = ?", (key,))
    return r["value"] if r else None


def meta_set(key: str, value: str) -> None:
    execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def rows(sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    with tx() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def row(sql: str, args: tuple = ()) -> dict[str, Any] | None:
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql: str, args: tuple = ()) -> int:
    with tx() as con:
        cur = con.execute(sql, args)
        return cur.lastrowid


def session_out(s: dict[str, Any]) -> dict[str, Any]:
    s = dict(s)
    raw = s.pop("conditions_json", None)
    s["hourly"] = json.loads(raw) if raw else None
    return s
