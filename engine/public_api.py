"""Allowlisted, read-only public programme and Malayalam news API."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from automation import AutomationError, parse_time
from automation_admin import schedule_report
from playout_status import RuntimeStatus


def _window(raw_path: str):
    params = parse_qs(urlparse(raw_path).query)
    start_value = (params.get("from") or [None])[0]
    end_value = (params.get("to") or [None])[0]
    if not start_value or not end_value:
        raise AutomationError("from and to timezone-aware ISO timestamps are required")
    start, end = parse_time(start_value), parse_time(end_value)
    if end <= start:
        raise AutomationError("range end must be after range start")
    if end - start > timedelta(days=14):
        raise AutomationError("public schedule range cannot exceed 14 days")
    return start, end


def _public_item(item: dict) -> dict:
    result = {
        "id": item["id"], "kind": item["kind"], "title": item["title"],
        "start_at": item["start_at"], "end_at": item["end_at"],
        "timezone": item.get("timezone"),
    }
    if item["kind"] == "news":
        result["language"] = "ml"
    return result


def dispatch_public(method: str, raw_path: str, store, recurring, status_path=None):
    """Return a safe public response or a 404 for unsupported methods/routes."""
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/")
    if method != "GET":
        return 404, {"error": "public route not found"}
    if path == "/api/public/now-playing":
        live = RuntimeStatus.read(status_path) if status_path else {"state": "offline", "stale": True}
        if live.get("stale") or live.get("state") != "playing":
            return 200, {"status": "offline", "title": None, "artist": None,
                         "kind": None, "language": None, "programme": None,
                         "started_at": None, "updated_at": live.get("updated_at"), "stale": True}
        return 200, {"status": "playing", "title": live.get("title"),
                     "artist": live.get("artist"), "kind": live.get("kind"),
                     "language": live.get("language"), "programme": live.get("programme"),
                     "started_at": live.get("started_at"), "updated_at": live.get("updated_at"),
                     "stale": False}
    if path not in {"/api/public/schedule", "/api/public/news"}:
        return 404, {"error": "public route not found"}
    try:
        start, end = _window(raw_path)
        report = schedule_report(store, start.isoformat(), end.isoformat())
        items = [item for item in report["items"] if item["enabled"]]
        if path == "/api/public/news":
            items = [item for item in items
                     if item["kind"] == "news" and item.get("language") == "ml"]
        else:
            items = [item for item in items if item["kind"] == "programme"]
            for item in recurring.occurrences(start.isoformat(), end.isoformat()):
                items.append({
                    "id": item["id"], "kind": "programme", "title": item["title"],
                    "start_at": item["start_at"], "end_at": item["end_at"],
                    "timezone": item["timezone"],
                })
        items.sort(key=lambda item: parse_time(item["start_at"]).timestamp())
        return 200, {
            "items": [_public_item(item) for item in items],
            "range": {"from": start.isoformat(), "to": end.isoformat()},
        }
    except (AutomationError, TypeError, ValueError) as exc:
        return 400, {"error": str(exc)}
