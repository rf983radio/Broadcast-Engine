"""RF983 RADIO automation domain: media catalogue, rotation and schedule planning.

This module deliberately separates broadcast decisions from audio output. It can
plan what should play, but it does not open devices, encode audio, or publish a
stream. The verified Part 1 audio pipeline must consume these decisions.
"""
from __future__ import annotations

import json
import random
import sqlite3
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AUDIO_EXTENSIONS = {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aac"}
NEWS_LANGUAGE = "ml"

# Default music mix: Malayalam receives 60%; the remaining four supported
# languages share the balance equally. Callers may override this policy.
DEFAULT_LANGUAGE_WEIGHTS = {"ml": 60, "ta": 10, "hi": 10, "en": 10, "te": 10}


def _language_code(value: str) -> str:
    """Normalise common catalogue language names and ISO-style short codes."""
    key = (value or "").strip().casefold().replace("_", "-")
    aliases = {
        "malayalam": "ml", "ml": "ml", "tamil": "ta", "ta": "ta",
        "hindi": "hi", "hi": "hi", "english": "en", "en": "en",
        "telugu": "te", "te": "te",
    }
    return aliases.get(key, key)


class AutomationError(ValueError):
    """Invalid automation configuration or request."""


def _append_audit_event(db, event, resource_id: str) -> None:
    """Append an audit event inside the caller's active SQLite transaction."""
    if event is None:
        return
    from audit_integrity import append_audit_in_transaction
    action, resource, details = event
    append_audit_in_transaction(
        db, action=action, resource=resource, resource_id=resource_id,
        details=details,
    )


@dataclass(frozen=True)
class Track:
    id: str
    title: str
    artist: str
    language: str
    category: str
    path: str
    duration_seconds: int
    enabled: bool = True
    album: str = ""


@dataclass(frozen=True)
class ScheduledItem:
    id: str
    kind: str
    title: str
    start_at: str
    end_at: str
    timezone: str
    media_path: str | None = None
    playlist_id: str | None = None
    language: str | None = None


@dataclass(frozen=True)
class PlayDecision:
    item_id: str
    kind: str
    title: str
    media_path: str
    reason: str
    scheduled_item_id: str | None = None


class AutomationStore:
    """SQLite-backed catalog. Safe for a single engine process."""

    def __init__(self, database: str | Path, media_root: str | Path):
        self.database = Path(database)
        self.media_root = Path(media_root).resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.media_root.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _init_schema(self) -> None:
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS tracks(
              id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL,
              language TEXT NOT NULL, category TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
              duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0),
              enabled INTEGER NOT NULL DEFAULT 1, added_at TEXT NOT NULL,
              album TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS playlists(
              id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS playlist_tracks(
              playlist_id TEXT NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
              track_id TEXT NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
              position INTEGER NOT NULL CHECK(position >= 0),
              PRIMARY KEY(playlist_id, track_id), UNIQUE(playlist_id, position)
            );
            CREATE TABLE IF NOT EXISTS programmes(
              id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
              start_at TEXT NOT NULL, end_at TEXT NOT NULL, timezone TEXT NOT NULL,
              playlist_id TEXT REFERENCES playlists(id), enabled INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS news(
              id TEXT PRIMARY KEY, title TEXT NOT NULL, media_path TEXT NOT NULL,
              language TEXT NOT NULL CHECK(language='ml'), start_at TEXT NOT NULL,
              duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0),
              enabled INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS play_history(
              id INTEGER PRIMARY KEY AUTOINCREMENT, track_id TEXT NOT NULL,
              played_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_programmes_time ON programmes(start_at,end_at);
            CREATE INDEX IF NOT EXISTS idx_news_time ON news(start_at);
            CREATE INDEX IF NOT EXISTS idx_history_track_time ON play_history(track_id,played_at);
            CREATE TABLE IF NOT EXISTS intro_slot_history(
              slot_key TEXT PRIMARY KEY, completed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS news_play_state(
              news_id TEXT PRIMARY KEY REFERENCES news(id) ON DELETE CASCADE,
              status TEXT NOT NULL CHECK(status IN ('retry','completed','failed')),
              attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
              next_attempt_at TEXT,
              completed_at TEXT,
              last_error TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_news_play_state_status ON news_play_state(status,next_attempt_at);
            CREATE TABLE IF NOT EXISTS operator_audit(
              id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
              action TEXT NOT NULL, resource TEXT NOT NULL, resource_id TEXT NOT NULL,
              details_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_operator_audit_at ON operator_audit(at);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tracks)")}
            if "album" not in columns:
                db.execute("ALTER TABLE tracks ADD COLUMN album TEXT NOT NULL DEFAULT ''")


    @staticmethod
    def _text(value: str, field: str, limit: int = 200) -> str:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
            raise AutomationError(f"{field} must be a non-empty string up to {limit} characters")
        return value.strip()

    def resolve_media(self, relative_path: str) -> Path:
        raw = self._text(relative_path, "media path", 500)
        candidate = (self.media_root / raw).resolve()
        try:
            candidate.relative_to(self.media_root)
        except ValueError as exc:
            raise AutomationError("media path must remain inside the configured media root") from exc
        if candidate.suffix.lower() not in AUDIO_EXTENSIONS:
            raise AutomationError("unsupported audio file extension")
        if not candidate.is_file():
            raise AutomationError("media file does not exist")
        if candidate.stat().st_size <= 0:
            raise AutomationError("media file is empty")
        return candidate

    def add_track(self, title: str, artist: str, language: str, category: str,
                  relative_path: str, duration_seconds: int, track_id: str | None = None,
                  audit_event: tuple | None = None, album: str = "") -> Track:
        title = self._text(title, "title")
        artist = self._text(artist, "artist")
        language = self._text(language, "language", 40).lower()
        category = self._text(category, "category", 80).lower()
        album = album.strip() if isinstance(album, str) else ""
        if len(album) > 200:
            raise AutomationError("album must be text up to 200 characters")
        media = self.resolve_media(relative_path)
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or duration_seconds <= 0:
            raise AutomationError("duration_seconds must be a positive integer")
        item_id = track_id or str(uuid.uuid4())
        with self._connect() as db:
            db.execute("""INSERT INTO tracks
                (id,title,artist,language,category,path,duration_seconds,enabled,added_at,album)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (item_id, title, artist, language, category,
                        str(media.relative_to(self.media_root)), duration_seconds, 1,
                        datetime.now(timezone.utc).isoformat(), album))
            _append_audit_event(db, audit_event, item_id)
        return Track(item_id, title, artist, language, category,
                     str(media.relative_to(self.media_root)), duration_seconds,
                     enabled=True, album=album)

    def list_tracks(self, enabled_only: bool = True) -> list[Track]:
        query = "SELECT * FROM tracks" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY title"
        with self._connect() as db:
            rows = db.execute(query).fetchall()
        return [Track(r["id"], r["title"], r["artist"], r["language"], r["category"],
                      r["path"], r["duration_seconds"], bool(r["enabled"]), r["album"]) for r in rows]

    def create_playlist(self, name: str, track_ids: Iterable[str], playlist_id: str | None = None,
                        audit_event: tuple | None = None) -> str:
        name = self._text(name, "playlist name")
        ids = list(track_ids)
        if len(ids) != len(set(ids)):
            raise AutomationError("playlist cannot contain duplicate track IDs")
        if not all(isinstance(x, str) for x in ids):
            raise AutomationError("track IDs must be strings")
        item_id = playlist_id or str(uuid.uuid4())
        with self._connect() as db:
            existing = set()
            # Keep each IN query below SQLite's conservative bind-parameter
            # limit so large station playlists are not capped at ~999 tracks.
            for offset in range(0, len(ids), 500):
                batch = ids[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                existing.update(
                    row[0] for row in db.execute(
                        f"SELECT id FROM tracks WHERE id IN ({placeholders})", batch
                    )
                )
            if existing != set(ids):
                raise AutomationError("playlist references an unknown track")
            db.execute("INSERT INTO playlists VALUES(?,?,?)",
                       (item_id, name, datetime.now(timezone.utc).isoformat()))
            db.executemany("INSERT INTO playlist_tracks VALUES(?,?,?)",
                           [(item_id, track_id, pos) for pos, track_id in enumerate(ids)])
            _append_audit_event(db, audit_event, item_id)
        return item_id

    def playlist_tracks(self, playlist_id: str) -> list[Track]:
        with self._connect() as db:
            rows = db.execute("""SELECT t.* FROM playlist_tracks p JOIN tracks t ON t.id=p.track_id
              WHERE p.playlist_id=? AND t.enabled=1 ORDER BY p.position""", (playlist_id,)).fetchall()
        return [Track(r["id"], r["title"], r["artist"], r["language"], r["category"],
                      r["path"], r["duration_seconds"], bool(r["enabled"]), r["album"]) for r in rows]

    def add_programme(self, title: str, start_at: str, end_at: str, timezone_name: str,
                      playlist_id: str | None = None, description: str = "",
                      programme_id: str | None = None,
                      audit_event: tuple | None = None) -> str:
        title = self._text(title, "programme title")
        if not isinstance(description, str):
            raise AutomationError("programme description must be text")
        if playlist_id is not None:
            playlist_id = self._text(playlist_id, "playlist_id", 128)
        if programme_id is not None:
            programme_id = self._text(programme_id, "programme_id", 128)
        try:
            zone = ZoneInfo(timezone_name)
            start = datetime.fromisoformat(start_at)
            end = datetime.fromisoformat(end_at)
        except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
            raise AutomationError("programme requires valid ISO timestamps and IANA timezone") from exc
        if start.tzinfo is None or end.tzinfo is None:
            raise AutomationError("programme timestamps must include timezone offsets")
        if end <= start:
            raise AutomationError("programme end must be after programme start")
        # Confirm the named timezone is valid; timestamps are stored as supplied.
        start.astimezone(zone)
        end.astimezone(zone)
        item_id = programme_id or str(uuid.uuid4())
        with self._connect() as db:
            if playlist_id is not None and db.execute(
                    "SELECT 1 FROM playlists WHERE id=?", (playlist_id,)).fetchone() is None:
                raise AutomationError("programme references an unknown playlist")
            db.execute("""INSERT INTO programmes(id,title,description,start_at,end_at,timezone,playlist_id)
                          VALUES(?,?,?,?,?,?,?)""",
                       (item_id, title, description[:1000], start.isoformat(), end.isoformat(),
                        timezone_name, playlist_id))
            _append_audit_event(db, audit_event, item_id)
        return item_id

    @staticmethod
    def news_slot_key(start: datetime, duration_seconds: int) -> str:
        """Validate a Part 7 bulletin slot and return its canonical Asia/Kolkata key."""
        if start.tzinfo is None:
            raise AutomationError("news start_at must include a timezone offset")
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or duration_seconds != 600:
            raise AutomationError("RF983 Malayalam bulletins must be exactly 600 seconds")
        local = start.astimezone(ZoneInfo("Asia/Kolkata"))
        if local.minute not in (0, 30) or local.second or local.microsecond:
            raise AutomationError("RF983 news must start at :00 or :30 Asia/Kolkata")
        return local.replace(second=0, microsecond=0).isoformat()

    def add_news(self, title: str, relative_path: str, start_at: str,
                 duration_seconds: int, language: str = NEWS_LANGUAGE,
                 news_id: str | None = None,
                 audit_event: tuple | None = None) -> str:
        if language.lower() != NEWS_LANGUAGE:
            raise AutomationError("RF983 news scheduling accepts Malayalam (ml) content only")
        title = self._text(title, "news title")
        media = self.resolve_media(relative_path)
        try:
            start = datetime.fromisoformat(start_at)
        except ValueError as exc:
            raise AutomationError("news start_at must be an ISO timestamp") from exc
        if start.tzinfo is None:
            raise AutomationError("news start_at must include a timezone offset")
        slot_key = self.news_slot_key(start, duration_seconds)
        if news_id is not None:
            if not isinstance(news_id, str) or not news_id.strip() or len(news_id.strip()) > 128:
                raise AutomationError("news_id must be non-empty text up to 128 characters")
            item_id = news_id.strip()
        else:
            item_id = str(uuid.uuid4())
        with self._connect() as db:
            for existing in db.execute("SELECT id,start_at,duration_seconds FROM news WHERE enabled=1"):
                try:
                    existing_key = self.news_slot_key(
                        datetime.fromisoformat(existing["start_at"]),
                        int(existing["duration_seconds"]),
                    )
                except (AutomationError, TypeError, ValueError):
                    continue
                if existing_key == slot_key:
                    raise AutomationError("a Malayalam bulletin is already scheduled for this 30-minute slot")
            db.execute("""INSERT INTO news(id,title,media_path,language,start_at,duration_seconds)
                          VALUES(?,?,?,?,?,?)""",
                       (item_id, title, str(media.relative_to(self.media_root)), NEWS_LANGUAGE,
                        start.isoformat(), duration_seconds))
            _append_audit_event(db, audit_event, item_id)
        return item_id

    def due_items(self, at: datetime) -> list[ScheduledItem]:
        if at.tzinfo is None:
            raise AutomationError("scheduler time must be timezone-aware")
        now = at.astimezone(timezone.utc)
        with self._connect() as db:
            programmes = db.execute("SELECT * FROM programmes WHERE enabled=1").fetchall()
            news = db.execute("""
                SELECT n.*, s.status AS playback_status, s.next_attempt_at
                FROM news n
                LEFT JOIN news_play_state s ON s.news_id=n.id
                WHERE n.enabled=1
            """).fetchall()
        result: list[ScheduledItem] = []
        for row in programmes:
            start, end = datetime.fromisoformat(row["start_at"]), datetime.fromisoformat(row["end_at"])
            if start <= now < end:
                result.append(ScheduledItem(row["id"], "programme", row["title"],
                    start.isoformat(), end.isoformat(), row["timezone"],
                    playlist_id=row["playlist_id"]))
        for row in news:
            start = datetime.fromisoformat(row["start_at"])
            try:
                self.news_slot_key(start, row["duration_seconds"])
            except (AutomationError, TypeError, ValueError):
                # Legacy or manually altered non-compliant bulletins fail closed.
                continue
            end = start + timedelta(seconds=row["duration_seconds"])
            start_utc = start.astimezone(timezone.utc)
            # A bulletin stays due after its nominal ten-minute duration until
            # it is completed or terminally failed. Compare normalized UTC
            # instants so stored offset variants cannot change due ordering.
            if row["playback_status"] in {"completed", "failed"} or start_utc > now:
                continue
            retry_at = row["next_attempt_at"]
            if retry_at:
                retry_utc = datetime.fromisoformat(retry_at).astimezone(timezone.utc)
                if retry_utc > now:
                    continue
            result.append(ScheduledItem(row["id"], "news", row["title"],
                start.isoformat(), end.isoformat(), "timestamp-offset",
                media_path=row["media_path"], language=row["language"]))
        # Recurring rules are expanded only around the requested instant; the
        # schedule store remains the source of truth for local timezone rules.
        from recurring import RecurringScheduleStore
        recurring = RecurringScheduleStore(self.database)
        window_start = (now - timedelta(seconds=1)).isoformat()
        window_end = (now + timedelta(seconds=1)).isoformat()
        for item in recurring.occurrences(window_start, window_end):
            start = datetime.fromisoformat(item["start_at"])
            end = datetime.fromisoformat(item["end_at"])
            if start.astimezone(timezone.utc) <= now < end.astimezone(timezone.utc):
                result.append(ScheduledItem(item["id"], "programme", item["title"],
                    item["start_at"], item["end_at"], item["timezone"],
                    playlist_id=item["playlist_id"]))
        # News wins over programme; programme wins over ordinary rotation.
        return sorted(result, key=lambda item: ({"news": 0, "programme": 1}.get(item.kind, 2), item.start_at))

    def intro_decision(self, at: datetime, relative_path: str | None,
                       exclude_news_ids: set[str] | None = None) -> PlayDecision | None:
        """Return the latest due 15-minute IST intro slot after eligible due news.

        exclude_news_ids is used only after Part 5 has rejected a bulletin for
        this due window. A rejected bulletin must not hold continuity hostage
        or prevent an otherwise-due station identity intro.
        """
        if at.tzinfo is None:
            raise AutomationError("intro scheduler time must be timezone-aware")
        if not relative_path:
            return None
        due = self.due_items(at)
        if exclude_news_ids:
            due = [item for item in due
                   if not (item.kind == "news" and item.id in exclude_news_ids)]
        if any(item.kind == "news" for item in due):
            return None
        media = self.resolve_media(relative_path)
        local = at.astimezone(ZoneInfo("Asia/Kolkata"))
        slot_minute = (local.minute // 15) * 15
        slot = local.replace(minute=slot_minute, second=0, microsecond=0)
        slot_key = slot.isoformat()
        slot_utc = slot.astimezone(timezone.utc)
        now_utc = at.astimezone(timezone.utc)
        with self._connect() as db:
            row = db.execute(
                "SELECT slot_key FROM intro_slot_history ORDER BY slot_key DESC LIMIT 1"
            ).fetchone()
            news_rows = db.execute(
                "SELECT start_at FROM news WHERE enabled=1"
            ).fetchall()
        if row is not None and slot <= datetime.fromisoformat(row["slot_key"]):
            return None
        # A later news bulletin supersedes an intro slot that was already
        # missed. A bulletin at the same clock boundary owns that boundary's
        # news-first slot; its intro remains pending until the bulletin ends.
        for news_row in news_rows:
            news_start = datetime.fromisoformat(news_row["start_at"])
            news_start_utc = news_start.astimezone(timezone.utc)
            if slot_utc < news_start_utc <= now_utc:
                return None
        return PlayDecision(
            item_id=slot_key, kind="intro", title="RF983 Station Intro",
            media_path=str(media.relative_to(self.media_root)),
            reason="fixed quarter-hour Asia/Kolkata station identity slot",
            scheduled_item_id=slot_key,
        )

    def record_intro_slot(self, slot_key: str, completed_at: datetime | None = None) -> None:
        """Persist a successfully completed quarter-hour intro slot exactly once."""
        try:
            slot = datetime.fromisoformat(slot_key)
        except (TypeError, ValueError) as exc:
            raise AutomationError("intro slot key must be an ISO timestamp") from exc
        local_slot = slot.astimezone(ZoneInfo("Asia/Kolkata")) if slot.tzinfo else None
        if (local_slot is None or local_slot.minute not in (0, 15, 30, 45)
                or local_slot.second != 0 or local_slot.microsecond != 0):
            raise AutomationError("intro slot key must be a timezone-aware quarter-hour boundary")
        when = completed_at or datetime.now(timezone.utc)
        if when.tzinfo is None:
            raise AutomationError("intro completion timestamp must be timezone-aware")
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO intro_slot_history(slot_key,completed_at) VALUES(?,?)",
                       (slot.isoformat(), when.astimezone(timezone.utc).isoformat()))

    def record_news_completion(self, news_id: str, completed_at: datetime | None = None) -> None:
        """Persist successful bulletin completion so polling/restarts cannot replay it."""
        when = completed_at or datetime.now(timezone.utc)
        if when.tzinfo is None:
            raise AutomationError("news completion timestamp must be timezone-aware")
        with self._connect() as db:
            # Serialize completion against concurrent failure callbacks. Without
            # an immediate write lock, a stale failure read can overwrite success.
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT INTO news_play_state
                    (news_id,status,attempts,next_attempt_at,completed_at,last_error)
                VALUES(?, 'completed', 0, NULL, ?, NULL)
                ON CONFLICT(news_id) DO UPDATE SET
                    status='completed', next_attempt_at=NULL,
                    completed_at=excluded.completed_at, last_error=NULL
            """, (news_id, when.astimezone(timezone.utc).isoformat()))

    def record_news_failure(self, news_id: str, reason: str,
                            failed_at: datetime | None = None,
                            max_attempts: int = 3) -> dict:
        """Record a bounded decoder/media failure; retry transient failures, then quarantine."""
        if not isinstance(reason, str) or not reason.strip():
            raise AutomationError("news failure reason must be non-empty text")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise AutomationError("max_attempts must be a positive integer")
        when = failed_at or datetime.now(timezone.utc)
        if when.tzinfo is None:
            raise AutomationError("news failure timestamp must be timezone-aware")
        with self._connect() as db:
            # Lock before reading attempts/status so concurrent callbacks cannot
            # lose increments or overwrite a completion with a stale retry.
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM news WHERE id=?", (news_id,)).fetchone() is None:
                raise AutomationError("news item not found")
            row = db.execute(
                "SELECT attempts,status FROM news_play_state WHERE news_id=?", (news_id,)
            ).fetchone()
            if row is not None and row["status"] == "completed":
                return {"status": "completed", "attempts": row["attempts"]}
            attempts = (row["attempts"] if row else 0) + 1
            terminal = attempts >= max_attempts
            status = "failed" if terminal else "retry"
            retry_at = None if terminal else (
                when.astimezone(timezone.utc) + timedelta(seconds=min(60 * attempts, 300))
            ).isoformat()
            db.execute("""
                INSERT INTO news_play_state
                    (news_id,status,attempts,next_attempt_at,completed_at,last_error)
                VALUES(?,?,?,?,NULL,?)
                ON CONFLICT(news_id) DO UPDATE SET
                    status=excluded.status, attempts=excluded.attempts,
                    next_attempt_at=excluded.next_attempt_at, last_error=excluded.last_error
            """, (news_id, status, attempts, retry_at, reason.strip()[:200]))
        return {"status": status, "attempts": attempts, "next_attempt_at": retry_at}

    def record_play(self, track_id: str, played_at: datetime | None = None) -> None:
        when = (played_at or datetime.now(timezone.utc))
        if when.tzinfo is None:
            raise AutomationError("play history timestamp must be timezone-aware")
        with self._connect() as db:
            db.execute("INSERT INTO play_history(track_id,played_at) VALUES(?,?)",
                       (track_id, when.astimezone(timezone.utc).isoformat()))

    def choose_track(self, playlist_id: str, at: datetime | None = None,
                     cooldown_tracks: int = 5, rng: random.Random | None = None,
                     cooldown_artists: int = 1,
                     language_weights: dict[str, float] | None = None) -> Track | None:
        """Choose music using recent-play language targets and repeat protection.

        Default mix: 60% Malayalam and 10% each Tamil, Hindi, English and Telugu.
        The last 20 recorded songs drive the proportional target, so rotation
        survives process restarts without a separate state database. Track and
        artist cooldowns remain stronger constraints than language preference.
        """
        if cooldown_tracks < 0:
            raise AutomationError("cooldown_tracks cannot be negative")
        if cooldown_artists < 0:
            raise AutomationError("cooldown_artists cannot be negative")
        tracks = self.playlist_tracks(playlist_id)
        if not tracks:
            return None
        with self._connect() as db:
            recent_rows = db.execute(
                """SELECT track_id FROM play_history
                   ORDER BY played_at DESC, id DESC LIMIT ?""",
                (cooldown_tracks,),
            ).fetchall() if cooldown_tracks else []
            artist_rows = db.execute(
                """SELECT lower(trim(t.artist)) AS artist_key
                   FROM play_history h JOIN tracks t ON t.id=h.track_id
                   GROUP BY lower(trim(t.artist))
                   ORDER BY MAX(h.played_at) DESC LIMIT ?""",
                (cooldown_artists,),
            ).fetchall() if cooldown_artists else []
        recent_tracks = {row["track_id"] for row in recent_rows}
        recent_artists = {row["artist_key"] for row in artist_rows}
        track_eligible = [track for track in tracks if track.id not in recent_tracks]
        # Preserve the established fallback for very small playlists: if every
        # track is cooling down, all tracks become eligible rather than stalling.
        if not track_eligible:
            track_eligible = tracks
        artist_eligible = [
            track for track in track_eligible
            if track.artist.strip().casefold() not in recent_artists
        ]
        eligible = artist_eligible or track_eligible

        weights = dict(DEFAULT_LANGUAGE_WEIGHTS if language_weights is None else language_weights)
        if not weights:
            raise AutomationError("language_weights must contain at least one language")
        normalised_weights: dict[str, float] = {}
        for language, weight in weights.items():
            code = _language_code(language)
            if not code or isinstance(weight, bool) or not isinstance(weight, (int, float)):
                raise AutomationError("language weights must map language codes to positive numbers")
            if weight < 0:
                raise AutomationError("language weights cannot be negative")
            normalised_weights[code] = float(weight)
        if not any(normalised_weights.values()):
            raise AutomationError("at least one language weight must be positive")

        # Share history across playlists, so programme changes do not reset mix.
        with self._connect() as db:
            history = db.execute(
                """SELECT t.language FROM play_history h
                   JOIN tracks t ON t.id=h.track_id
                   ORDER BY h.played_at DESC, h.id DESC LIMIT 20"""
            ).fetchall()
        recent_counts: dict[str, int] = {}
        for row in history:
            code = _language_code(row["language"])
            recent_counts[code] = recent_counts.get(code, 0) + 1

        available: dict[str, list[Track]] = {}
        for track in eligible:
            available.setdefault(_language_code(track.language), []).append(track)
        weighted_languages = {
            language: candidates for language, candidates in available.items()
            if normalised_weights.get(language, 0) > 0
        }
        if not weighted_languages:
            return (rng or random.SystemRandom()).choice(eligible)

        total_weight = sum(normalised_weights[language] for language in weighted_languages)
        history_size = len(history)
        if history_size == 0:
            target_languages = [max(weighted_languages, key=lambda lang: normalised_weights[lang])]
        else:
            deficits = {
                language: (history_size * normalised_weights[language] / total_weight)
                          - recent_counts.get(language, 0)
                for language in weighted_languages
            }
            best_deficit = max(deficits.values())
            target_languages = [language for language, deficit in deficits.items()
                                if deficit == best_deficit]
        chooser = rng or random.SystemRandom()
        chosen_language = chooser.choice(sorted(target_languages))
        return chooser.choice(weighted_languages[chosen_language])

    def next_decision(self, playlist_id: str, at: datetime,
                      fallback_path: str | None = None, cooldown_tracks: int = 5,
                      failover_playlist_id: str | None = None,
                      exclude_news_ids: set[str] | None = None,
                      rng: random.Random | None = None,
                      language_weights: dict[str, float] | None = None) -> PlayDecision | None:
        due = self.due_items(at)
        if exclude_news_ids:
            due = [item for item in due
                   if not (item.kind == "news" and item.id in exclude_news_ids)]
        if due and due[0].kind == "news":
            item = due[0]
            return PlayDecision(item.id, "news", item.title, item.media_path or "",
                                "scheduled Malayalam news", item.id)
        if due and due[0].kind == "programme" and due[0].playlist_id:
            playlist_id = due[0].playlist_id
        scheduled_id = due[0].id if due and due[0].kind == "programme" else None
        track = self.choose_track(playlist_id, at, cooldown_tracks, rng=rng,
                                  language_weights=language_weights)
        if track:
            return PlayDecision(track.id, "music", track.title,
                                track.path, "scheduled playlist rotation", scheduled_id)
        # A separately configured continuity playlist is tried only when the
        # active/default playlist has no eligible catalogue tracks. News keeps
        # absolute priority, and a programme's assigned playlist remains primary.
        if failover_playlist_id and failover_playlist_id != playlist_id:
            failover_track = self.choose_track(
                failover_playlist_id, at, cooldown_tracks, rng=rng,
                language_weights=language_weights,
            )
            if failover_track:
                return PlayDecision(
                    failover_track.id, "music", failover_track.title,
                    failover_track.path, "failover playlist rotation", scheduled_id,
                )
        if fallback_path:
            media = self.resolve_media(fallback_path)
            return PlayDecision("fallback", "fallback", "Fallback audio",
                                str(media.relative_to(self.media_root)),
                                "primary and failover playlists unavailable")
        return None

    def validate_library(self) -> dict[str, list[str]]:
        missing: list[str] = []
        invalid: list[str] = []
        for track in self.list_tracks(enabled_only=False):
            try:
                self.resolve_media(track.path)
            except AutomationError as exc:
                (missing if "does not exist" in str(exc) or "empty" in str(exc) else invalid).append(track.id)
        return {"missing_or_empty": missing, "invalid": invalid}


def parse_time(value: str) -> datetime:
    """Parse an ISO timestamp and reject naive values."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise AutomationError("time must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise AutomationError("time must include timezone information")
    return parsed


def serialise_decision(decision: PlayDecision | None) -> str:
    return json.dumps(asdict(decision) if decision else None, ensure_ascii=False, sort_keys=True)
