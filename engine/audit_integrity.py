"""Tamper-evident hash chain for local RF983 operator audit events."""
from __future__ import annotations
import hashlib, hmac, json
from datetime import datetime, timezone
from typing import Any

GENESIS = "0" * 64

def _payload(row: Any, previous_hash: str) -> bytes:
    value = {"id": int(row["id"]), "at": str(row["at"]),
        "action": str(row["action"]), "resource": str(row["resource"]),
        "resource_id": str(row["resource_id"]), "details_json": str(row["details_json"]),
        "previous_hash": previous_hash}
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")

def _digest(row: Any, previous_hash: str) -> str:
    return hashlib.sha256(_payload(row, previous_hash)).hexdigest()

def ensure_audit_chain(store) -> None:
    """Create chain storage and backfill pre-existing audit rows exactly once."""
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS operator_audit_chain(
            audit_id INTEGER PRIMARY KEY REFERENCES operator_audit(id),
            previous_hash TEXT NOT NULL, entry_hash TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS operator_audit_chain_meta(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            initialized INTEGER NOT NULL CHECK(initialized=1))""")
        marker = db.execute("SELECT initialized FROM operator_audit_chain_meta WHERE singleton=1").fetchone()
        audit_count = db.execute("SELECT COUNT(*) FROM operator_audit").fetchone()[0]
        chain_count = db.execute("SELECT COUNT(*) FROM operator_audit_chain").fetchone()[0]
        if marker is None:
            # First deployment only: backfill legacy events once. A later deletion
            # of chain rows must remain detectable, never silently rebuilt.
            if chain_count == 0 and audit_count:
                previous = GENESIS
                for row in db.execute("SELECT * FROM operator_audit ORDER BY id").fetchall():
                    digest = _digest(row, previous)
                    db.execute("INSERT INTO operator_audit_chain VALUES(?,?,?)",
                        (row["id"], previous, digest))
                    previous = digest
            db.execute("INSERT INTO operator_audit_chain_meta VALUES(1,1)")

def append_audit_in_transaction(db, *, action: str, resource: str, resource_id: str,
                                 details: dict[str, Any], at: str | None = None) -> int:
    """Append an audit event using the caller's active SQLite transaction."""
    timestamp = at or datetime.now(timezone.utc).isoformat()
    details_json = json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    audit_count = db.execute("SELECT COUNT(*) FROM operator_audit").fetchone()[0]
    chain_count = db.execute("SELECT COUNT(*) FROM operator_audit_chain").fetchone()[0]
    previous = GENESIS
    rows = db.execute("""SELECT a.*,c.previous_hash,c.entry_hash
        FROM operator_audit a LEFT JOIN operator_audit_chain c ON c.audit_id=a.id
        ORDER BY a.id""").fetchall()
    for row in rows:
        if row["entry_hash"] is None or row["previous_hash"] != previous:
            raise RuntimeError("operator audit chain is invalid; refusing to append")
        expected = _digest(row, previous)
        if not hmac.compare_digest(expected, row["entry_hash"]):
            raise RuntimeError("operator audit chain is invalid; refusing to append")
        previous = row["entry_hash"]
    if audit_count != chain_count:
        raise RuntimeError("operator audit chain is incomplete; refusing to append")
    cursor = db.execute("INSERT INTO operator_audit(at,action,resource,resource_id,details_json) VALUES(?,?,?,?,?)",
        (timestamp, action, resource, resource_id, details_json))
    audit_id = cursor.lastrowid
    row = db.execute("SELECT * FROM operator_audit WHERE id=?", (audit_id,)).fetchone()
    digest = _digest(row, previous)
    db.execute("INSERT INTO operator_audit_chain VALUES(?,?,?)", (audit_id, previous, digest))
    return int(audit_id)


def append_audit(store, *, action: str, resource: str, resource_id: str,
                 details: dict[str, Any], at: str | None = None) -> int:
    """Append an event and its hash link atomically."""
    ensure_audit_chain(store)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        return append_audit_in_transaction(
            db, action=action, resource=resource, resource_id=resource_id,
            details=details, at=at,
        )

def verify_audit_chain(store) -> dict[str, Any]:
    """Verify every event, predecessor link and absence of missing chain rows."""
    ensure_audit_chain(store)
    with store._connect() as db:
        rows = db.execute("""SELECT a.*,c.previous_hash,c.entry_hash
            FROM operator_audit a LEFT JOIN operator_audit_chain c ON c.audit_id=a.id
            ORDER BY a.id""").fetchall()
        chain_count = db.execute("SELECT COUNT(*) FROM operator_audit_chain").fetchone()[0]
        audit_count = db.execute("SELECT COUNT(*) FROM operator_audit").fetchone()[0]
    previous, invalid_id, head_hash = GENESIS, None, GENESIS
    for row in rows:
        if row["entry_hash"] is None or row["previous_hash"] != previous:
            invalid_id = int(row["id"]); break
        expected = _digest(row, previous)
        if not hmac.compare_digest(expected, row["entry_hash"]):
            invalid_id = int(row["id"]); break
        previous = row["entry_hash"]; head_hash = row["entry_hash"]
    valid = invalid_id is None and audit_count == chain_count
    return {"schema_version": 1, "valid": valid, "entries": int(audit_count),
        "head_hash": head_hash, "first_invalid_id": invalid_id,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "scope": "local SHA-256 tamper-evidence; not signed provenance or protection from a privileged host/database administrator"}
