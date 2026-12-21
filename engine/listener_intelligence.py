"""Privacy-first aggregate Icecast listener telemetry.

Only integer listener counts and UTC sample timestamps are persisted. No IP
addresses, user agents, cookies, referrers, mount URLs or listener identifiers.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from ipaddress import ip_address
from typing import Any

DEFAULT_DB = "/var/lib/rf983/listener-intelligence.sqlite3"
DEFAULT_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 365
MAX_RESPONSE_BYTES = 1_000_000


class _NoRedirect(HTTPRedirectHandler):
    """Never follow an Icecast status endpoint redirect off the local host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _utc(value: datetime | None = None) -> datetime:
    result = value or datetime.now(timezone.utc)
    if result.tzinfo is None:
        raise ValueError("sample timestamp must include a timezone")
    return result.astimezone(timezone.utc)


def _safe_local_status_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Icecast stats URL must be an HTTP(S) URL on loopback")
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Icecast stats URL must not contain credentials, query or fragment")
    try:
        address = ip_address(parsed.hostname)
    except ValueError:
        if parsed.hostname.lower() != "localhost":
            raise ValueError("Icecast stats URL must target loopback only")
    else:
        if not address.is_loopback:
            raise ValueError("Icecast stats URL must target loopback only")
    return value


def extract_listener_count(payload: dict[str, Any], mount: str) -> int:
    """Extract only the configured mount's aggregate current listener count."""
    if not isinstance(payload, dict) or not isinstance(mount, str) or not mount.startswith("/"):
        raise ValueError("invalid Icecast status payload or mount")
    icestats = payload.get("icestats")
    if not isinstance(icestats, dict):
        raise ValueError("Icecast status payload is missing icestats")
    sources = icestats.get("source", [])
    if isinstance(sources, dict):
        sources = [sources]
    if not isinstance(sources, list):
        raise ValueError("Icecast source list is invalid")
    matches = [item for item in sources if isinstance(item, dict) and item.get("mount") == mount]
    if len(matches) != 1:
        raise ValueError("configured Icecast mount was not found uniquely")
    count = matches[0].get("listeners")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > 10_000_000:
        raise ValueError("Icecast listener count is invalid")
    return count


def fetch_listener_count(status_url: str, mount: str, *, timeout: float = 4.0) -> int:
    """Read local Icecast status JSON; never return or persist the URL."""
    safe_url = _safe_local_status_url(status_url)
    if not 0.1 <= float(timeout) <= 15:
        raise ValueError("timeout must be between 0.1 and 15 seconds")
    request = Request(safe_url, headers={"Accept": "application/json", "User-Agent": "RF983-Listener-Intelligence/1"})
    try:
        with build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            final = _safe_local_status_url(response.geturl())
            if final != safe_url or int(response.status) != 200:
                raise ValueError("Icecast stats endpoint returned an unexpected response")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Icecast stats request failed: {type(exc).__name__}") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Icecast stats response exceeds the safe size limit")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Icecast stats response is not valid JSON") from None
    return extract_listener_count(payload, mount)


class ListenerStore:
    """Local SQLite store containing only aggregate listener-count samples."""

    def __init__(self, database: str | Path | None = None, retention_days: int | None = None):
        if retention_days is None:
            try:
                retention_days = int(os.environ.get("RF983_LISTENER_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)))
            except ValueError:
                raise ValueError("RF983_LISTENER_RETENTION_DAYS must be an integer") from None
        if isinstance(retention_days, bool) or not isinstance(retention_days, int) or not 1 <= retention_days <= MAX_RETENTION_DAYS:
            raise ValueError("retention_days must be between 1 and 365")
        self.database = Path(database or os.environ.get("RF983_LISTENER_DB", DEFAULT_DB))
        self.retention_days = retention_days
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS listener_samples (
                sampled_at TEXT PRIMARY KEY,
                listener_count INTEGER NOT NULL CHECK(listener_count >= 0)
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS listener_samples_at ON listener_samples(sampled_at)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=5)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=5000")
        return db

    def record(self, listener_count: int, sampled_at: datetime | None = None) -> dict[str, Any]:
        if isinstance(listener_count, bool) or not isinstance(listener_count, int) or not 0 <= listener_count <= 10_000_000:
            raise ValueError("listener_count must be an integer from 0 to 10000000")
        stamp = _utc(sampled_at).isoformat()
        cutoff = (_utc(sampled_at) - timedelta(days=self.retention_days)).isoformat()
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO listener_samples(sampled_at, listener_count) VALUES (?, ?)",
                       (stamp, listener_count))
            removed = db.execute("DELETE FROM listener_samples WHERE sampled_at < ?", (cutoff,)).rowcount
        return {"recorded": True, "sampled_at": stamp, "listener_count": listener_count,
                "expired_samples_removed": max(0, removed)}

    def summary(self, *, hours: int = 24, now: datetime | None = None) -> dict[str, Any]:
        if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 24 * 30:
            raise ValueError("hours must be between 1 and 720")
        current = _utc(now)
        cutoff = (current - timedelta(hours=hours)).isoformat()
        with closing(self._connect()) as db, db:
            rows = db.execute(
                "SELECT sampled_at, listener_count FROM listener_samples WHERE sampled_at >= ? AND sampled_at <= ? ORDER BY sampled_at",
                (cutoff, current.isoformat())).fetchall()
        counts = [row[1] for row in rows]
        return {
            "available": bool(rows), "window_hours": hours,
            "from": cutoff, "to": current.isoformat(),
            "sample_count": len(rows),
            "current_listeners": counts[-1] if counts else None,
            "peak_listeners": max(counts) if counts else None,
            "average_listeners": round(sum(counts) / len(counts), 2) if counts else None,
            "samples": [{"sampled_at": stamp, "listeners": count} for stamp, count in rows[-500:]],
            "privacy": {"mode": "aggregate_only", "stores_listener_identity": False,
                        "stores_ip_addresses": False, "retention_days": self.retention_days},
        }


def collect_once(*, status_url: str | None = None, mount: str | None = None,
                 database: str | Path | None = None, retention_days: int | None = None) -> dict[str, Any]:
    url = status_url or os.environ.get("RF983_ICECAST_STATS_URL", "")
    target_mount = mount or os.environ.get("RF983_ICECAST_MOUNT", "/rf983.mp3")
    if not url:
        raise ValueError("RF983_ICECAST_STATS_URL is not configured")
    count = fetch_listener_count(url, target_mount)
    return ListenerStore(database, retention_days).record(count)
