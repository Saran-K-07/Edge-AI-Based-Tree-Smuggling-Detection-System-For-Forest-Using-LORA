"""SQLite event log for alerts, heartbeats and detections."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    ts_iso TEXT NOT NULL,
    node_id TEXT,
    kind TEXT NOT NULL,
    label TEXT,
    score REAL,
    image_path TEXT,
    rssi REAL,
    snr REAL,
    battery_v REAL,
    meta TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
"""


class EventStore:
    def __init__(self, db_path: str | Path, snapshot_dir: str | Path | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if snapshot_dir is not None:
            self.snapshot_dir = Path(snapshot_dir)
            self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def add(
        self,
        kind: str,
        node_id: str | None = None,
        label: str | None = None,
        score: float | None = None,
        image_path: str | None = None,
        rssi: float | None = None,
        snr: float | None = None,
        battery_v: float | None = None,
        meta: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> int:
        ts = time.time() if ts is None else ts
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO events
                   (ts, ts_iso, node_id, kind, label, score, image_path,
                    rssi, snr, battery_v, meta)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    ts,
                    iso,
                    node_id,
                    kind,
                    label,
                    score,
                    image_path,
                    rssi,
                    snr,
                    battery_v,
                    json.dumps(meta) if meta else None,
                ),
            )
            return int(cur.lastrowid)

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, event_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE id = ?", (event_id,)
            ).fetchone()
        return dict(row) if row else None

    def update_meta(self, event_id: int, updates: dict[str, Any]) -> None:
        """Merge keys into an event's JSON metadata."""
        event = self.get(event_id)
        if not event:
            return
        meta = {}
        if event.get("meta"):
            try:
                meta = json.loads(event["meta"])
            except ValueError:
                meta = {}
        meta.update(updates)
        with self._connect() as conn:
            conn.execute(
                "UPDATE events SET meta = ? WHERE id = ?",
                (json.dumps(meta), event_id),
            )

    def today_counts(self) -> dict[str, int]:
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT kind, COUNT(*) AS n FROM events
                   WHERE ts >= ? GROUP BY kind""",
                (start.timestamp(),),
            ).fetchall()
        return {row["kind"]: row["n"] for row in rows}

    def node_status(self, heartbeat_window_s: float = 1800) -> list[dict[str, Any]]:
        cutoff = time.time() - heartbeat_window_s
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT node_id, MAX(ts) AS last_ts, battery_v, rssi, snr
                   FROM events
                   WHERE kind = 'heartbeat' AND node_id IS NOT NULL
                   GROUP BY node_id ORDER BY last_ts DESC"""
            ).fetchall()
        return [
            {
                "node_id": row["node_id"],
                "last_seen": datetime.fromtimestamp(
                    row["last_ts"], tz=timezone.utc
                ).isoformat(timespec="seconds"),
                "online": row["last_ts"] >= cutoff,
                "battery_v": row["battery_v"],
                "rssi": row["rssi"],
                "snr": row["snr"],
            }
            for row in rows
        ]
