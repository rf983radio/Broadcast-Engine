"""Read-only operational views for playlists and the broadcast schedule."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from automation import AutomationError, AutomationStore, parse_time


def list_playlists(store: AutomationStore) -> list[dict[str, Any]]:
    with store._connect() as db:
        rows = db.execute("SELECT id,name,created_at FROM playlists ORDER BY name").fetchall()
    result = []
    for row in rows:
        tracks = store.playlist_tracks(row["id"])
        result.append({
            "id": row["id"], "name": row["name"], "created_at": row["created_at"],
            "track_count": len(tracks),
            "duration_seconds": sum(track.duration_seconds for track in tracks),
            "tracks": [{"id": t.id, "title": t.title, "artist": t.artist,
                        "language": t.language, "duration_seconds": t.duration_seconds}
                       for t in tracks],
        })
    return result


def list_programmes(store: AutomationStore) -> list[dict[str, Any]]:
    with store._connect() as db:
        rows = db.execute(
            "SELECT id,title,description,start_at,end_at,timezone,playlist_id,enabled "
            "FROM programmes ORDER BY start_at"
        ).fetchall()
    return [dict(row) for row in rows]


def list_news(store: AutomationStore) -> list[dict[str, Any]]:
    with store._connect() as db:
        rows = db.execute(
            "SELECT id,title,media_path,language,start_at,duration_seconds,enabled "
            "FROM news ORDER BY start_at"
        ).fetchall()
    return [dict(row) for row in rows]


def schedule_report(store: AutomationStore, start_value: str, end_value: str) -> dict[str, Any]:
    start, end = parse_time(start_value), parse_time(end_value)
    if end <= start:
        raise AutomationError("schedule range end must be after start")
    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    entries: list[dict[str, Any]] = []
    for item in list_programmes(store):
        item_start, item_end = parse_time(item["start_at"]), parse_time(item["end_at"])
        if item_start.astimezone(timezone.utc) < end_utc and item_end.astimezone(timezone.utc) > start_utc:
            entries.append({
                "id": item["id"], "kind": "programme", "title": item["title"],
                "start_at": item["start_at"], "end_at": item["end_at"],
                "timezone": item["timezone"], "playlist_id": item["playlist_id"],
                "enabled": bool(item["enabled"]),
            })
    for item in list_news(store):
        item_start = parse_time(item["start_at"])
        item_end = item_start.timestamp() + int(item["duration_seconds"])
        if item_start.astimezone(timezone.utc) < end_utc and item_end > start_utc.timestamp():
            entries.append({
                "id": item["id"], "kind": "news", "title": item["title"],
                "start_at": item["start_at"],
                "end_at": datetime.fromtimestamp(item_end, timezone.utc).isoformat(),
                "timezone": "timestamp-offset", "language": "ml",
                "enabled": bool(item["enabled"]),
            })
    entries.sort(key=lambda item: parse_time(item["start_at"]).astimezone(timezone.utc))
    # News intentionally interrupts a programme and is therefore not reported as a conflict.
    programmes = [x for x in entries if x["kind"] == "programme" and x["enabled"]]
    conflicts = []
    for index, left in enumerate(programmes):
        for right in programmes[index + 1:]:
            left_start, left_end = parse_time(left["start_at"]), parse_time(left["end_at"])
            right_start, right_end = parse_time(right["start_at"]), parse_time(right["end_at"])
            if left_start < right_end and right_start < left_end:
                conflicts.append({
                    "type": "overlapping_programmes",
                    "item_ids": [left["id"], right["id"]],
                    "titles": [left["title"], right["title"]],
                    "overlap_start": max(left_start, right_start).isoformat(),
                    "overlap_end": min(left_end, right_end).isoformat(),
                    "severity": "warning",
                    "message": "Both programmes are active in this window; the current planner selects the earliest-starting programme.",
                })
    return {
        "range": {"start_at": start.isoformat(), "end_at": end.isoformat()},
        "items": entries,
        "conflicts": conflicts,
        "counts": {
            "programmes": sum(x["kind"] == "programme" for x in entries),
            "news": sum(x["kind"] == "news" for x in entries),
            "conflicts": len(conflicts),
        },
    }
