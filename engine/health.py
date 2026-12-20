"""Playout health evaluation and durable, deduplicated incident history."""
from __future__ import annotations
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

def evaluate(snapshot: dict, *, checked_at: str | None = None) -> dict:
    state = snapshot.get("state", "unknown")
    stale = bool(snapshot.get("stale", state in {"offline", "unknown"}))
    error = snapshot.get("error")
    if stale or state in {"offline", "unknown", "stopped"}:
        severity, code, message = "critical", "playout_unavailable", "Playout is offline or its heartbeat is stale."
    elif state == "recovering" or error:
        severity, code, message = "critical", str(error or "playout_recovering")[:80], "Playout is recovering from an operational failure."
    elif snapshot.get("audio_warning"):
        severity, code, message = "warning", "sustained_audio_silence", "Decoded audio has remained below the configured level threshold."
    elif snapshot.get("clipping_warning"):
        severity, code, message = "warning", "sustained_audio_clipping", "Decoded audio contains sustained near-full-scale samples; inspect source gain and encoding."
    elif state == "playing":
        severity, code, message = "healthy", "ok", "Playout reports an active media handoff with audio above the silence threshold."
    elif state in {"starting", "connecting", "idle"}:
        severity, code, message = "warning", f"playout_{state}", f"Playout is {state}; active audio handoff is not confirmed."
    else:
        severity, code, message = "critical", "playout_state_unknown", "Playout reported an unrecognised runtime state."
    return {"status": "healthy" if severity == "healthy" else ("degraded" if severity == "warning" else "critical"),
            "severity": severity, "code": code, "message": message, "runtime_state": state,
            "stale": stale, "restart_count": max(0, int(snapshot.get("restart_count") or 0)),
            "updated_at": snapshot.get("updated_at"),
            "audio_level_dbfs": snapshot.get("audio_level_dbfs"),
            "silence_seconds": snapshot.get("silence_seconds", 0.0), "audio_warning": bool(snapshot.get("audio_warning")),
            "peak_dbfs": snapshot.get("peak_dbfs"), "clipped_samples": snapshot.get("clipped_samples", 0),
            "clipping_ratio": snapshot.get("clipping_ratio", 0.0),
            "clipping_seconds": snapshot.get("clipping_seconds", 0.0),
            "clipping_warning": bool(snapshot.get("clipping_warning")),
            "checked_at": checked_at or _now()}

class IncidentLedger:
    """SQLite incident ledger; repeated observations update rather than spam incidents."""
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT NOT NULL,
                severity TEXT NOT NULL, code TEXT NOT NULL, message TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ("active", "resolved")),
                first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, resolved_at TEXT,
                occurrences INTEGER NOT NULL DEFAULT 1)""")
            db.execute("CREATE INDEX IF NOT EXISTS incidents_status_last_seen ON incidents(status, last_seen)")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def observe(self, health: dict) -> dict | None:
        now = health["checked_at"]
        issue = None if health["severity"] == "healthy" else health
        fingerprint = issue["code"] if issue else None
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("SELECT id, fingerprint FROM incidents WHERE status=?", ("active",)).fetchall()
            for row in active:
                if row["fingerprint"] != fingerprint:
                    db.execute("UPDATE incidents SET status=?, resolved_at=? WHERE id=?", ("resolved", now, row["id"]))
            if issue is None:
                return None
            row = db.execute("SELECT * FROM incidents WHERE fingerprint=? AND status=? ORDER BY id DESC LIMIT 1", (fingerprint, "active")).fetchone()
            if row:
                db.execute("UPDATE incidents SET last_seen=?, occurrences=occurrences+1, severity=?, message=? WHERE id=?",
                           (now, issue["severity"], issue["message"], row["id"]))
                incident_id = row["id"]
            else:
                cur = db.execute("INSERT INTO incidents (fingerprint,severity,code,message,status,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)",
                                 (fingerprint, issue["severity"], issue["code"], issue["message"], "active", now, now))
                incident_id = cur.lastrowid
            return dict(db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone())

    def list(self, limit: int = 50) -> list[dict]:
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        with self._connect() as db:
            rows = db.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(row) for row in rows]
