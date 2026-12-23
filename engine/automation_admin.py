"""Operator management operations and read-only schedule reports."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from automation import AutomationError, AutomationStore, NEWS_LANGUAGE, parse_time
from audit_integrity import append_audit, append_audit_in_transaction, ensure_audit_chain

_STATION_ZONE = ZoneInfo("Asia/Kolkata")


def _audit(store: AutomationStore, action: str, resource: str, resource_id: str,
           details: dict[str, Any] | None = None) -> None:
    append_audit(
        store, action=action, resource=resource, resource_id=resource_id,
        details=details or {}, at=datetime.now(timezone.utc).isoformat(),
    )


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


def update_track(store: AutomationStore, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    allowed = {"title", "artist", "language", "category", "path", "duration_seconds", "enabled"}
    if not changes or set(changes) - allowed:
        raise AutomationError("track update contains no fields or unsupported fields")
    ensure_audit_chain(store)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM tracks WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise AutomationError("track not found")
        values = dict(row)
        for key, value in changes.items():
            if key in {"title", "artist"}:
                values[key] = store._text(value, key)
            elif key in {"language", "category"}:
                values[key] = store._text(value, key, 80).lower()
            elif key == "path":
                media = store.resolve_media(value)
                values[key] = str(media.relative_to(store.media_root))
            elif key == "duration_seconds":
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    raise AutomationError("duration_seconds must be a positive integer")
                values[key] = value
            elif key == "enabled":
                if not isinstance(value, bool):
                    raise AutomationError("enabled must be a boolean")
                values[key] = int(value)
        db.execute(
            "UPDATE tracks SET title=?,artist=?,language=?,category=?,path=?,duration_seconds=?,enabled=? WHERE id=?",
            (values["title"], values["artist"], values["language"], values["category"],
             values["path"], values["duration_seconds"], values["enabled"], item_id),
        )
        append_audit_in_transaction(db, action="update", resource="track", resource_id=item_id, details={"fields": sorted(changes)})
    return {"id": item_id, "title": values["title"], "artist": values["artist"],
            "language": values["language"], "category": values["category"],
            "path": values["path"], "duration_seconds": values["duration_seconds"],
            "enabled": bool(values["enabled"])}


def update_playlist(store: AutomationStore, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    if not changes or set(changes) - {"name", "track_ids"}:
        raise AutomationError("playlist update accepts name and/or track_ids")
    ensure_audit_chain(store)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT id,name FROM playlists WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise AutomationError("playlist not found")
        name = store._text(changes.get("name", row["name"]), "playlist name")
        if "track_ids" in changes:
            ids = changes["track_ids"]
            if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
                raise AutomationError("track_ids must be an array of strings")
            if len(ids) != len(set(ids)):
                raise AutomationError("playlist cannot contain duplicate track IDs")
            existing = {r[0] for r in db.execute(
                f"SELECT id FROM tracks WHERE id IN ({','.join('?' for _ in ids)})", ids
            )} if ids else set()
            if existing != set(ids):
                raise AutomationError("playlist references an unknown track")
            db.execute("DELETE FROM playlist_tracks WHERE playlist_id=?", (item_id,))
            db.executemany("INSERT INTO playlist_tracks VALUES(?,?,?)",
                           [(item_id, track_id, pos) for pos, track_id in enumerate(ids)])
        db.execute("UPDATE playlists SET name=? WHERE id=?", (name, item_id))
        append_audit_in_transaction(db, action="update", resource="playlist", resource_id=item_id, details={"fields": sorted(changes)})
    return {"id": item_id, "name": name}


def update_programme(store: AutomationStore, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    allowed = {"title", "description", "start_at", "end_at", "timezone", "playlist_id", "enabled"}
    if not changes or set(changes) - allowed:
        raise AutomationError("programme update contains no fields or unsupported fields")
    ensure_audit_chain(store)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM programmes WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise AutomationError("programme not found")
        values = dict(row)
        values.update(changes)
        values["title"] = store._text(values["title"], "programme title")
        values["description"] = str(values["description"])[:1000]
        values["timezone"] = store._text(values["timezone"], "timezone", 80)
        start, end = parse_time(values["start_at"]), parse_time(values["end_at"])
        if end <= start:
            raise AutomationError("programme end must be after programme start")
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            start.astimezone(ZoneInfo(values["timezone"]))
            end.astimezone(ZoneInfo(values["timezone"]))
        except ZoneInfoNotFoundError as exc:
            raise AutomationError("programme timezone must be a valid IANA timezone") from exc
        if values["playlist_id"] is not None:
            if not isinstance(values["playlist_id"], str) or not db.execute(
                "SELECT 1 FROM playlists WHERE id=?", (values["playlist_id"],)
            ).fetchone():
                raise AutomationError("programme playlist_id does not exist")
        if not isinstance(values["enabled"], (bool, int)) or values["enabled"] not in (0, 1, False, True):
            raise AutomationError("enabled must be a boolean")
        db.execute(
            "UPDATE programmes SET title=?,description=?,start_at=?,end_at=?,timezone=?,playlist_id=?,enabled=? WHERE id=?",
            (values["title"], values["description"], start.isoformat(), end.isoformat(),
             values["timezone"], values["playlist_id"], int(values["enabled"]), item_id),
        )
        append_audit_in_transaction(db, action="update", resource="programme", resource_id=item_id, details={"fields": sorted(changes)})
    return {"id": item_id, "title": values["title"], "enabled": bool(values["enabled"])}


def update_news(store: AutomationStore, item_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    allowed = {"title", "path", "start_at", "duration_seconds", "language", "enabled"}
    if not changes or set(changes) - allowed:
        raise AutomationError("news update contains no fields or unsupported fields")
    if changes.get("language", NEWS_LANGUAGE) != NEWS_LANGUAGE:
        raise AutomationError("RF983 news scheduling accepts Malayalam (ml) content only")
    ensure_audit_chain(store)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM news WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise AutomationError("news item not found")
        values = dict(row)
        values.update(changes)
        values["title"] = store._text(values["title"], "news title")
        media = store.resolve_media(values.get("path", values["media_path"]))
        start = parse_time(values["start_at"])
        duration = values["duration_seconds"]
        slot_key = store.news_slot_key(start, duration)
        if not isinstance(values["enabled"], (bool, int)) or values["enabled"] not in (0, 1, False, True):
            raise AutomationError("enabled must be a boolean")
        if bool(values["enabled"]):
            for existing in db.execute(
                "SELECT id,start_at,duration_seconds FROM news WHERE enabled=1 AND id<>?",
                (item_id,),
            ):
                try:
                    existing_key = store.news_slot_key(
                        parse_time(existing["start_at"]), existing["duration_seconds"]
                    )
                except (AutomationError, TypeError, ValueError):
                    continue
                if existing_key == slot_key:
                    raise AutomationError("a Malayalam bulletin is already scheduled for this 30-minute slot")
        db.execute(
            "UPDATE news SET title=?,media_path=?,language='ml',start_at=?,duration_seconds=?,enabled=? WHERE id=?",
            (values["title"], str(media.relative_to(store.media_root)), start.isoformat(),
             duration, int(values["enabled"]), item_id),
        )
        append_audit_in_transaction(db, action="update", resource="news", resource_id=item_id, details={"fields": sorted(changes)})
    return {"id": item_id, "title": values["title"], "language": "ml",
            "enabled": bool(values["enabled"])}


def delete_resource(store: AutomationStore, resource: str, item_id: str) -> None:
    tables = {"track": "tracks", "playlist": "playlists",
              "programme": "programmes", "news": "news"}
    if resource not in tables:
        raise AutomationError("unsupported resource")
    ensure_audit_chain(store)
    with store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if resource == "playlist" and db.execute(
            "SELECT 1 FROM programmes WHERE playlist_id=? LIMIT 1", (item_id,)
        ).fetchone():
            raise AutomationError("cannot delete a playlist assigned to a programme")
        cursor = db.execute(f"DELETE FROM {tables[resource]} WHERE id=?", (item_id,))
        if cursor.rowcount == 0:
            raise AutomationError(f"{resource} not found")
        append_audit_in_transaction(db, action="delete", resource=resource, resource_id=item_id, details={})


def list_audit(store: AutomationStore, limit: int = 50) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise AutomationError("audit limit must be between 1 and 200")
    with store._connect() as db:
        rows = db.execute(
            "SELECT id,at,action,resource,resource_id,details_json FROM operator_audit ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    import json

    def safe_details(raw: str) -> dict[str, Any]:
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return {"integrity_error": "malformed_details_json"}
        return value if isinstance(value, dict) else {"integrity_error": "details_not_object"}

    return [{"id": r["id"], "at": r["at"], "action": r["action"],
             "resource": r["resource"], "resource_id": r["resource_id"],
             "details": safe_details(r["details_json"])} for r in rows]


def schedule_report(store: AutomationStore, start_value: str, end_value: str) -> dict[str, Any]:
    start, end = parse_time(start_value), parse_time(end_value)
    if end <= start:
        raise AutomationError("schedule range end must be after start")
    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    entries: list[dict[str, Any]] = []
    for item in list_programmes(store):
        item_start, item_end = parse_time(item["start_at"]), parse_time(item["end_at"])
        if item_start.astimezone(timezone.utc) < end_utc and item_end.astimezone(timezone.utc) > start_utc:
            item_zone = ZoneInfo(item["timezone"])
            entries.append({
                "id": item["id"], "kind": "programme", "title": item["title"],
                "start_at": item_start.astimezone(item_zone).isoformat(),
                "end_at": item_end.astimezone(item_zone).isoformat(),
                "timezone": item["timezone"], "playlist_id": item["playlist_id"],
                "enabled": bool(item["enabled"]),
            })
    for item in list_news(store):
        item_start = parse_time(item["start_at"])
        item_end = item_start + timedelta(seconds=int(item["duration_seconds"]))
        if (item_start.astimezone(timezone.utc) < end_utc
                and item_end.astimezone(timezone.utc) > start_utc):
            entries.append({
                "id": item["id"], "kind": "news", "title": item["title"],
                "start_at": item_start.astimezone(_STATION_ZONE).isoformat(),
                "end_at": item_end.astimezone(_STATION_ZONE).isoformat(),
                "timezone": "Asia/Kolkata", "language": "ml",
                "enabled": bool(item["enabled"]),
            })
    entries.sort(key=lambda item: parse_time(item["start_at"]).astimezone(timezone.utc))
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
                    "message": "Both programmes are active in this window; resolve the overlap before playback integration.",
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
