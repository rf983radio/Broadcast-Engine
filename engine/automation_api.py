"""Versioned HTTP route adapter for the RF983 automation domain."""
from __future__ import annotations

import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from automation import AutomationError, AutomationStore, parse_time
from automation_admin import list_news, list_playlists, list_programmes, schedule_report

ROOT = Path(__file__).resolve().parent
STORE = AutomationStore(
    os.environ.get("RF983_AUTOMATION_DB", str(ROOT / "data" / "automation.sqlite3")),
    os.environ.get("RF983_MEDIA_ROOT", str(ROOT / "media")),
)


def dispatch(method: str, raw_path: str, body: dict | None = None):
    """Return (status, JSON payload) for /api/v2 routes, or None if not handled."""
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/")
    if not path.startswith("/api/v2/"):
        return None
    body = body or {}
    try:
        if method == "GET" and path == "/api/v2/tracks":
            return 200, {"items": [asdict(x) for x in STORE.list_tracks()]}
        if method == "GET" and path == "/api/v2/playlists":
            return 200, {"items": list_playlists(STORE)}
        if method == "GET" and path == "/api/v2/programmes":
            return 200, {"items": list_programmes(STORE)}
        if method == "GET" and path == "/api/v2/news":
            return 200, {"items": list_news(STORE)}
        if method == "GET" and path == "/api/v2/schedule":
            params = parse_qs(parsed.query)
            start = (params.get("from") or [None])[0]
            end = (params.get("to") or [None])[0]
            if not start or not end:
                raise AutomationError("from and to timezone-aware ISO timestamps are required")
            return 200, schedule_report(STORE, start, end)
        if method == "GET" and path == "/api/v2/library/validate":
            return 200, STORE.validate_library()
        if method == "GET" and path == "/api/v2/automation/next":
            params = parse_qs(parsed.query)
            playlist_id = (params.get("playlist_id") or [""])[0]
            if not playlist_id:
                raise AutomationError("playlist_id is required")
            at = parse_time((params.get("at") or [datetime.now().astimezone().isoformat()])[0])
            fallback = (params.get("fallback_path") or [None])[0]
            cooldown = int((params.get("cooldown_tracks") or ["5"])[0])
            decision = STORE.next_decision(playlist_id, at, fallback, cooldown)
            return 200, {"decision": asdict(decision) if decision else None}
        if method == "POST" and path == "/api/v2/tracks":
            track = STORE.add_track(
                body.get("title"), body.get("artist"), body.get("language"),
                body.get("category"), body.get("path"), body.get("duration_seconds")
            )
            return 201, {"item": asdict(track)}
        if method == "POST" and path == "/api/v2/playlists":
            playlist_id = STORE.create_playlist(body.get("name"), body.get("track_ids", []))
            return 201, {"id": playlist_id}
        if method == "POST" and path == "/api/v2/programmes":
            programme_id = STORE.add_programme(
                body.get("title"), body.get("start_at"), body.get("end_at"),
                body.get("timezone", "Asia/Kolkata"), body.get("playlist_id"),
                body.get("description", "")
            )
            return 201, {"id": programme_id}
        if method == "POST" and path == "/api/v2/news":
            news_id = STORE.add_news(
                body.get("title"), body.get("path"), body.get("start_at"),
                body.get("duration_seconds"), body.get("language", "ml")
            )
            return 201, {"id": news_id, "language": "ml"}
        return 404, {"error": "automation route not found"}
    except (AutomationError, TypeError, ValueError) as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:
        # Do not leak filesystem paths or SQL internals to API clients.
        return 500, {"error": "automation request failed", "detail": type(exc).__name__}
