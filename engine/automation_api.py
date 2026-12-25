"""Versioned HTTP route adapter for the RF983 automation domain."""
from __future__ import annotations

import os
import sqlite3
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from automation import AutomationError, AutomationStore, parse_time
from automation_admin import (_audit, delete_resource, list_audit, list_news, list_playlists, list_programmes, schedule_report, update_news, update_playlist, update_programme, update_track)
from recurring import RecurringScheduleStore
from playout_status import RuntimeStatus
from health import IncidentLedger, evaluate
from stream_probe import probe_stream
from audit_integrity import verify_audit_chain

ROOT = Path(__file__).resolve().parent
STORE = AutomationStore(
    os.environ.get("RF983_AUTOMATION_DB", str(ROOT / "data" / "automation.sqlite3")),
    os.environ.get("RF983_MEDIA_ROOT", str(ROOT / "media")),
)
RECURRING = RecurringScheduleStore(STORE.database)
HEALTH = IncidentLedger(os.environ.get('RF983_HEALTH_DB', str(ROOT / 'data' / 'health.sqlite3')))



def dispatch(method: str, raw_path: str, body: dict | None = None):
    """Return (status, JSON payload) for /api/v2 routes, or None if not handled."""
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/")
    if not path.startswith("/api/v2/"):
        return None
    body = body or {}
    try:
        if method in {"POST", "PUT", "PATCH", "DELETE"}:
            integrity = verify_audit_chain(STORE)
            if not integrity["valid"]:
                return 503, {"error": "operator audit integrity verification failed; mutations are disabled"}
        if method == "GET" and path == "/api/v2/stream/probe":
            stream_url = os.environ.get("RF983_PUBLIC_STREAM_URL", "")
            if not stream_url:
                return 503, {"ok": False, "message": "RF983_PUBLIC_STREAM_URL is not configured"}
            return 200, probe_stream(stream_url)
        if method == "POST" and path == "/api/v2/playout/commands":
            if body.get("action") != "skip":
                raise AutomationError("only the skip action is currently supported")
            from playout_control import enqueue_skip
            queued = enqueue_skip(on_requested=lambda command: _audit(
                STORE, "command_requested", "playout", command["target_item_id"],
                {"action": "skip", "command_id": command["id"]},
            ))
            return 202, queued
        if method == "GET" and path == "/api/v2/playout/commands/latest":
            from playout_control import read_command_result
            return 200, read_command_result()
        if method == "GET" and path == "/api/v2/playout/status":
            status_path = os.environ.get("RF983_PLAYOUT_STATUS_FILE", str(ROOT / "data" / "playout-status.json"))
            return 200, RuntimeStatus.read(status_path)
        if method == "GET" and path == "/api/v2/health":
            status_path = os.environ.get("RF983_PLAYOUT_STATUS_FILE", str(ROOT / "data" / "playout-status.json"))
            health = evaluate(RuntimeStatus.read(status_path))
            return 200, {"health": health, "active_incident": HEALTH.observe(health)}
        if method == "GET" and path == "/api/v2/incidents":
            params = parse_qs(parsed.query)
            limit = int((params.get("limit") or ["50"])[0])
            return 200, {"items": HEALTH.list(limit)}
        if method == "GET" and path == "/api/v2/incident-timeline":
            params = parse_qs(parsed.query)
            limit = int((params.get("limit") or ["50"])[0])
            from incident_timeline import build_timeline
            return 200, build_timeline(
                HEALTH.list(200),
                monitor_path=os.environ.get("RF983_MONITOR_REPORT_FILE"),
                watchdog_path=os.environ.get("RF983_WATCHDOG_EVENTS_FILE"),
                limit=limit,
            )
        if method == "GET" and path == "/api/v2/tracks":
            return 200, {"items": [asdict(x) for x in STORE.list_tracks()]}
        if method == "GET" and path == "/api/v2/playlists":
            return 200, {"items": list_playlists(STORE)}
        if method == "GET" and path == "/api/v2/programmes":
            return 200, {"items": list_programmes(STORE)}
        if method == "GET" and path == "/api/v2/recurring-programmes":
            return 200, {"items": RECURRING.list()}
        if method == "GET" and path == "/api/v2/recurring-programmes/occurrences":
            params = parse_qs(parsed.query)
            start = (params.get("from") or [None])[0]
            end = (params.get("to") or [None])[0]
            if not start or not end:
                raise AutomationError("from and to timezone-aware ISO timestamps are required")
            return 200, RECURRING.report(start, end)
        if method == "GET" and path == "/api/v2/news":
            return 200, {"items": list_news(STORE)}
        if method == "GET" and path == "/api/v2/audit/verify":
            return 200, verify_audit_chain(STORE)
        if method == "GET" and path == "/api/v2/audit":
            params = parse_qs(parsed.query)
            limit = int((params.get("limit") or ["50"])[0])
            return 200, {"items": list_audit(STORE, limit)}
        if method == "GET" and path == "/api/v2/schedule/analysis":
            params = parse_qs(parsed.query)
            start = (params.get("from") or [None])[0]
            end = (params.get("to") or [None])[0]
            if not start or not end:
                raise AutomationError("from and to timezone-aware ISO timestamps are required")
            from schedule_intelligence import analyze_schedule
            return 200, analyze_schedule(STORE, RECURRING, start, end)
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
            ml_share = int((params.get("language_ml_percent") or ["60"])[0])
            if not 0 <= ml_share <= 100:
                raise AutomationError("language_ml_percent must be between 0 and 100")
            other_share = (100 - ml_share) / 4
            language_weights = {"ml": ml_share, "ta": other_share, "hi": other_share,
                                "en": other_share, "te": other_share}
            decision = STORE.next_decision(
                playlist_id, at, fallback, cooldown, language_weights=language_weights
            )
            return 200, {"decision": asdict(decision) if decision else None}
        if method == "POST" and path == "/api/v2/tracks":
            track = STORE.add_track(
                body.get("title"), body.get("artist"), body.get("language"),
                body.get("category"), body.get("path"), body.get("duration_seconds"),
                audit_event=("create", "track", {"fields": ["title", "artist", "language", "category", "album", "path", "duration_seconds"]}),
                album=body.get("album", "")
            )
            return 201, {"item": asdict(track)}
        if method == "POST" and path == "/api/v2/playlists":
            playlist_id = STORE.create_playlist(
                body.get("name"), body.get("track_ids", []),
                audit_event=("create", "playlist", {"fields": ["name", "track_ids"]}),
            )
            return 201, {"id": playlist_id}
        if method == "POST" and path == "/api/v2/programmes":
            programme_id = STORE.add_programme(
                body.get("title"), body.get("start_at"), body.get("end_at"),
                body.get("timezone", "Asia/Kolkata"), body.get("playlist_id"),
                body.get("description", ""),
                audit_event=("create", "programme", {"fields": ["title", "start_at", "end_at", "timezone", "playlist_id", "description"]}),
            )
            return 201, {"id": programme_id}
        if method == "POST" and path == "/api/v2/recurring-programmes":
            item = RECURRING.create(
                body.get("title"), body.get("weekday"), body.get("start_time"),
                body.get("end_time"), body.get("timezone", "Asia/Kolkata"),
                body.get("effective_from"), body.get("effective_until"),
                body.get("playlist_id"),
                audit_event=("create", "recurring_programme", {"fields": ["title", "weekday", "start_time", "end_time", "timezone",
                               "effective_from", "effective_until", "playlist_id"]}),
            )
            return 201, {"item": item}
        if method == "POST" and path == "/api/v2/news":
            news_id = STORE.add_news(
                body.get("title"), body.get("path"), body.get("start_at"),
                body.get("duration_seconds"), body.get("language", "ml"),
                news_id=body.get("news_id"),
                audit_event=("create", "news", {"fields": ["news_id", "title", "path", "start_at", "duration_seconds", "language"]}),
            )
            return 201, {"id": news_id, "language": "ml"}
        parts = [unquote(part) for part in path.split("/") if part]
        if len(parts) == 4 and parts[:3] == ["api", "v2", "recurring-programmes"] and method in {"PUT", "PATCH"}:
            item_id = parts[3]
            item = RECURRING.update(
                item_id, body,
                audit_event=("update", "recurring_programme", {"fields": sorted(body.keys())}),
            )
            return 200, {"item": item}
        if len(parts) == 4 and parts[:2] == ["api", "v2"] and method in {"PUT", "PATCH"}:
            resource, item_id = parts[2], parts[3]
            handlers = {"tracks": update_track, "playlists": update_playlist,
                        "programmes": update_programme, "news": update_news}
            handler = handlers.get(resource)
            if handler is None:
                return 404, {"error": "automation resource not found"}
            return 200, {"item": handler(STORE, item_id, body)}
        if len(parts) == 4 and parts[:3] == ["api", "v2", "recurring-programmes"] and method == "DELETE":
            item_id = parts[3]
            RECURRING.delete(item_id, audit_event=("delete", "recurring_programme", {}))
            return 200, {"deleted": True, "resource": "recurring_programme", "id": item_id}
        if len(parts) == 4 and parts[:2] == ["api", "v2"] and method == "DELETE":
            resource, item_id = parts[2], parts[3]
            singular = {"tracks": "track", "playlists": "playlist",
                        "programmes": "programme", "news": "news"}.get(resource)
            if singular is None:
                return 404, {"error": "automation resource not found"}
            delete_resource(STORE, singular, item_id)
            return 200, {"deleted": True, "resource": singular, "id": item_id}
        return 404, {"error": "automation route not found"}
    except (AutomationError, TypeError, ValueError) as exc:
        return 400, {"error": str(exc)}
    except sqlite3.IntegrityError:
        return 409, {"error": "operation conflicts with existing automation records"}
    except Exception as exc:
        # Do not leak filesystem paths or SQL internals to API clients.
        return 500, {"error": "automation request failed", "detail": type(exc).__name__}
