"""Structured request telemetry with bounded, append-only SQLite measurements."""
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).isoformat()


class ObservabilityRepository:
    def __init__(self, database_path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS observability_requests(
                    id TEXT PRIMARY KEY, route TEXT NOT NULL, method TEXT NOT NULL,
                    status_code INTEGER NOT NULL, duration_ms REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_observability_time
                    ON observability_requests(created_at);
                CREATE TRIGGER IF NOT EXISTS prevent_observability_update
                BEFORE UPDATE ON observability_requests BEGIN
                    SELECT RAISE(ABORT,'Observability records are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS prevent_observability_delete
                BEFORE DELETE ON observability_requests BEGIN
                    SELECT RAISE(ABORT,'Observability records are immutable');
                END;
            """)

    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return _Connection(db)

    def record_request(self, route, method, status_code, duration_ms):
        if not isinstance(status_code, int) or not isinstance(duration_ms, (int, float)) or duration_ms < 0:
            raise ValueError("Invalid request metric")
        with self.db() as db:
            db.execute("INSERT INTO observability_requests VALUES(?,?,?,?,?,?)", (
                str(uuid.uuid4()), str(route)[:300], str(method)[:12],
                status_code, float(duration_ms), _now(),
            ))

    def summary(self, hours=24):
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max(1, min(int(hours), 168)))).isoformat()
        with self.db() as db:
            totals = db.execute("""
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(CASE WHEN status_code>=400 THEN 1 ELSE 0 END),0) AS errors,
                       COALESCE(AVG(duration_ms),0) AS average_latency_ms,
                       COALESCE(MAX(duration_ms),0) AS max_latency_ms
                FROM observability_requests WHERE created_at>=?
            """, (cutoff,)).fetchone()
            routes = db.execute("""
                SELECT route,COUNT(*) AS requests,
                       SUM(CASE WHEN status_code>=400 THEN 1 ELSE 0 END) AS errors,
                       AVG(duration_ms) AS average_latency_ms
                FROM observability_requests WHERE created_at>=?
                GROUP BY route ORDER BY requests DESC LIMIT 50
            """, (cutoff,)).fetchall()
        total = dict(totals)
        total["error_rate_pct"] = round(total["errors"] / total["requests"] * 100, 2) if total["requests"] else 0
        total["average_latency_ms"] = round(total["average_latency_ms"], 2)
        total["max_latency_ms"] = round(total["max_latency_ms"], 2)
        return {"window_hours": int(hours), "summary": total,
                "routes": [dict(row) for row in routes], "status": "measured" if total["requests"] else "no_request_data"}


class _Connection:
    def __init__(self, connection):
        self.connection = connection
    def __enter__(self):
        return self.connection
    def __exit__(self, kind, value, traceback):
        if kind:
            self.connection.rollback()
        else:
            self.connection.commit()
        self.connection.close()
