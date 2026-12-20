"""Weekly recurring programme rules and bounded occurrence expansion.

Rules use local wall-clock time plus an IANA timezone. Occurrences are
materialised as timezone-aware instants for reporting; this module does not
start playback or change the one-stream ownership model.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from automation import AutomationError, parse_time, _append_audit_event


class RecurringScheduleStore:
    def __init__(self, database: str | Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS recurring_programmes(
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    timezone TEXT NOT NULL,
                    effective_from TEXT NOT NULL,
                    effective_until TEXT,
                    playlist_id TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS idx_recurring_weekday ON recurring_programmes(weekday,enabled)")

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _clock(value: str, field: str) -> time:
        try:
            parsed = time.fromisoformat(value)
        except (TypeError, ValueError) as exc:
            raise AutomationError(f"{field} must use HH:MM or HH:MM:SS") from exc
        if parsed.tzinfo is not None:
            raise AutomationError(f"{field} must be a local wall-clock time")
        return parsed

    def create(self, title: str, weekday: int, start_time: str, end_time: str,
               timezone_name: str, effective_from: str, effective_until: str | None = None,
               playlist_id: str | None = None, item_id: str | None = None,
               audit_event: tuple | None = None) -> dict:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise AutomationError("title must be a non-empty string up to 200 characters")
        if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise AutomationError("weekday must be an integer from 0 (Monday) to 6 (Sunday)")
        start = self._clock(start_time, "start_time")
        end = self._clock(end_time, "end_time")
        try:
            ZoneInfo(timezone_name)
            first = date.fromisoformat(effective_from)
            last = date.fromisoformat(effective_until) if effective_until else None
        except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
            raise AutomationError("timezone and effective dates must be valid") from exc
        if last and last < first:
            raise AutomationError("effective_until cannot be before effective_from")
        if playlist_id is not None:
            if not isinstance(playlist_id, str) or not playlist_id:
                raise AutomationError("playlist_id must be a non-empty string or null")
            with self._connect() as db:
                if db.execute("SELECT 1 FROM playlists WHERE id=?", (playlist_id,)).fetchone() is None:
                    raise AutomationError("recurring programme references an unknown playlist")
        record_id = item_id or str(uuid.uuid4())
        with self._connect() as db:
            db.execute("""INSERT INTO recurring_programmes
                (id,title,weekday,start_time,end_time,timezone,effective_from,effective_until,playlist_id)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (record_id,title.strip(),weekday,start.isoformat(),end.isoformat(),timezone_name,
                 first.isoformat(),last.isoformat() if last else None,playlist_id))
            _append_audit_event(db, audit_event, record_id)
        return self.get(record_id)

    def get(self, item_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT * FROM recurring_programmes WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise AutomationError("recurring programme not found")
        return dict(row)

    def list(self, enabled_only: bool = False) -> list[dict]:
        query = "SELECT * FROM recurring_programmes"
        if enabled_only:
            query += " WHERE enabled=1"
        query += " ORDER BY weekday,start_time,title"
        with self._connect() as db:
            return [dict(row) for row in db.execute(query).fetchall()]

    def update(self, item_id: str, changes: dict, audit_event: tuple | None = None) -> dict:
        allowed = {"title","weekday","start_time","end_time","timezone","effective_from","effective_until","playlist_id","enabled"}
        if not changes or set(changes) - allowed:
            raise AutomationError("recurring programme update contains no fields or unsupported fields")
        current = self.get(item_id)
        merged = {**current, **changes}
        # Validate the complete replacement through a temporary in-memory rule.
        if not isinstance(merged["title"],str) or not merged["title"].strip() or len(merged["title"].strip()) > 200:
            raise AutomationError("title must be a non-empty string up to 200 characters")
        weekday=merged["weekday"]
        if isinstance(weekday,bool) or not isinstance(weekday,int) or not 0 <= weekday <= 6:
            raise AutomationError("weekday must be an integer from 0 (Monday) to 6 (Sunday)")
        self._clock(merged["start_time"],"start_time")
        self._clock(merged["end_time"],"end_time")
        try:
            ZoneInfo(merged["timezone"])
            first=date.fromisoformat(merged["effective_from"])
            last=date.fromisoformat(merged["effective_until"]) if merged["effective_until"] else None
        except (TypeError,ValueError,ZoneInfoNotFoundError) as exc:
            raise AutomationError("timezone and effective dates must be valid") from exc
        if last and last < first:
            raise AutomationError("effective_until cannot be before effective_from")
        if not isinstance(merged["enabled"],(bool,int)) or merged["enabled"] not in (0,1,False,True):
            raise AutomationError("enabled must be a boolean")
        if merged["playlist_id"] is not None:
            if not isinstance(merged["playlist_id"], str) or not merged["playlist_id"]:
                raise AutomationError("playlist_id must be a non-empty string or null")
            with self._connect() as db:
                if db.execute("SELECT 1 FROM playlists WHERE id=?", (merged["playlist_id"],)).fetchone() is None:
                    raise AutomationError("recurring programme references an unknown playlist")
        with self._connect() as db:
            db.execute("""UPDATE recurring_programmes SET title=?,weekday=?,start_time=?,end_time=?,
                timezone=?,effective_from=?,effective_until=?,playlist_id=?,enabled=? WHERE id=?""",
                (merged["title"].strip(),weekday,merged["start_time"],merged["end_time"],
                 merged["timezone"],merged["effective_from"],merged["effective_until"],
                 merged["playlist_id"],int(bool(merged["enabled"])),item_id))
            _append_audit_event(db, audit_event, item_id)
        return self.get(item_id)

    def delete(self, item_id: str, audit_event: tuple | None = None) -> None:
        with self._connect() as db:
            cursor=db.execute("DELETE FROM recurring_programmes WHERE id=?",(item_id,))
            if cursor.rowcount == 0:
                raise AutomationError("recurring programme not found")
            _append_audit_event(db, audit_event, item_id)

    def occurrences(self, start_at: str, end_at: str, max_days: int = 93,
                    max_occurrences: int = 5000) -> list[dict]:
        if (isinstance(max_occurrences, bool) or not isinstance(max_occurrences, int)
                or not 1 <= max_occurrences <= 10000):
            raise AutomationError("max_occurrences must be between 1 and 10000")
        start = parse_time(start_at).astimezone(ZoneInfo("UTC"))
        end = parse_time(end_at).astimezone(ZoneInfo("UTC"))
        if end <= start:
            raise AutomationError("range end must be after start")
        if end - start > timedelta(days=max_days):
            raise AutomationError(f"recurring schedule range cannot exceed {max_days} days")
        output = []
        for rule in self.list(enabled_only=True):
            zone = ZoneInfo(rule["timezone"])
            first = date.fromisoformat(rule["effective_from"])
            last = date.fromisoformat(rule["effective_until"]) if rule["effective_until"] else None
            day = start.astimezone(zone).date() - timedelta(days=1)
            final = end.astimezone(zone).date()
            while day <= final:
                if day.weekday() == rule["weekday"] and day >= first and (last is None or day <= last):
                    local_start = datetime.combine(day, time.fromisoformat(rule["start_time"]), zone)
                    local_end = datetime.combine(day, time.fromisoformat(rule["end_time"]), zone)
                    if local_end <= local_start:
                        local_end += timedelta(days=1)
                    utc_start = local_start.astimezone(ZoneInfo("UTC"))
                    utc_end = local_end.astimezone(ZoneInfo("UTC"))
                    if utc_start < end and utc_end > start:
                        output.append({
                            "id": rule["id"], "title": rule["title"],
                            "start_at": local_start.isoformat(), "end_at": local_end.isoformat(),
                            "timezone": rule["timezone"], "playlist_id": rule["playlist_id"],
                            "weekday": rule["weekday"],
                        })
                        if len(output) > max_occurrences:
                            raise AutomationError(
                                f"recurring schedule expansion exceeds {max_occurrences} occurrences"
                            )
                day += timedelta(days=1)
        output.sort(key=lambda item: parse_time(item["start_at"]).astimezone(ZoneInfo("UTC")))
        return output

    def report(self, start_at: str, end_at: str) -> dict:
        items=self.occurrences(start_at,end_at)
        conflicts=[]
        for index,left in enumerate(items):
            a=parse_time(left["start_at"]).astimezone(ZoneInfo("UTC"))
            b=parse_time(left["end_at"]).astimezone(ZoneInfo("UTC"))
            for right in items[index+1:]:
                c=parse_time(right["start_at"]).astimezone(ZoneInfo("UTC"))
                d=parse_time(right["end_at"]).astimezone(ZoneInfo("UTC"))
                if c >= b:
                    break
                if a < d and c < b:
                    conflicts.append({"ids":[left["id"],right["id"]],
                      "titles":[left["title"],right["title"]],
                      "overlap_start":max(a,c).isoformat(),"overlap_end":min(b,d).isoformat()})
        return {"items":items,"conflicts":conflicts,"counts":{"occurrences":len(items),"conflicts":len(conflicts)}}
