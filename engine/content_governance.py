"""Fail-closed RF983 content rights and Malayalam editorial governance.

This module is a local policy registry, not a legal opinion or source of licence
approvals. It deliberately does not fetch news, infer copyright, recognise
spoken language, or start playback. Callers must check eligibility immediately
before a media item is handed to the audio pipeline.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit


_HAS_DESCRIPTOR_RELATIVE_OPEN = os.open in os.supports_dir_fd


class GovernanceError(ValueError):
    """Invalid governance record or request."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aware(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise GovernanceError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise GovernanceError(f"{field} must include a timezone offset")
    return parsed.astimezone(timezone.utc)


def _text(value: str, field: str, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise GovernanceError(f"{field} must be a non-empty string up to {limit} characters")
    return value.strip()


def _identifier(value: str | None, field: str) -> str:
    return _text(value, field, 128) if value is not None else str(uuid.uuid4())


def _open_directory_chain(path: Path) -> int:
    """Open an absolute directory path without following any symlink component."""
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
            or not hasattr(os, "O_DIRECTORY") or not _HAS_DESCRIPTOR_RELATIVE_OPEN):
        raise GovernanceError("descriptor-safe media access is unavailable on this platform")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(path.anchor or "/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _sha256_descriptor(descriptor: int) -> str:
    """Hash the already-open media object, never reopening its pathname."""
    before = os.fstat(descriptor)
    if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
        raise GovernanceError("media file is missing, empty or not a regular file")
    if before.st_nlink != 1:
        raise GovernanceError("media file must not have additional hard links")
    digest = hashlib.sha256()
    os.lseek(descriptor, 0, os.SEEK_SET)
    while True:
        chunk = os.read(descriptor, 1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
    after = os.fstat(descriptor)
    identity_before = (before.st_dev, before.st_ino, before.st_size,
                       before.st_mtime_ns, before.st_ctime_ns)
    identity_after = (after.st_dev, after.st_ino, after.st_size,
                      after.st_mtime_ns, after.st_ctime_ns)
    if identity_before != identity_after:
        raise GovernanceError("media file changed while being hashed")
    return digest.hexdigest()


def _normalise_headline(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold(), flags=re.UNICODE))


def _is_malayalam_script(value: str) -> bool:
    letters = [c for c in value if c.isalpha()]
    return bool(letters) and all("\u0d00" <= c <= "\u0d7f" for c in letters)


def _validate_metadata(asset_type: str, metadata: dict) -> None:
    """Validate supplied catalogue metadata without inventing missing values."""
    if not isinstance(metadata, dict):
        raise GovernanceError("metadata must be an object")
    allowed = {"title", "artist", "album", "language", "languages", "genre", "subgenre", "duration_ms", "release_year", "explicit", "clean_edit", "isrc", "mood", "energy", "original_filename", "provenance", "codec", "container", "sample_rate", "channels"}
    unknown = set(metadata) - allowed
    if unknown:
        raise GovernanceError("unsupported metadata fields: " + ",".join(sorted(unknown)))
    for field in ("title", "artist", "album", "genre", "subgenre", "isrc", "mood",
                  "original_filename", "provenance", "codec", "container"):
        if field in metadata:
            _text(metadata[field], field, 500)
    if "language" in metadata and (
            not isinstance(metadata["language"], str) or
            not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", metadata["language"])):
        raise GovernanceError("language must be a valid BCP-47-style tag")
    languages = metadata.get("languages", [metadata["language"]] if "language" in metadata else None)
    if languages is not None and (not isinstance(languages, list) or not languages or any(
            not isinstance(tag, str) or not re.fullmatch(
                r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", tag) for tag in languages)):
        raise GovernanceError("language/languages must contain valid BCP-47-style tags")
    if "language" in metadata and "languages" in metadata and metadata["language"].casefold() not in {
            tag.casefold() for tag in metadata["languages"]}:
        raise GovernanceError("language must be included in languages when both are supplied")
    if languages is not None and len({tag.casefold() for tag in languages}) != len(languages):
        raise GovernanceError("languages must not contain duplicate tags")
    for field in ("duration_ms", "sample_rate", "channels", "release_year"):
        if field in metadata and (isinstance(metadata[field], bool) or not isinstance(metadata[field], int) or metadata[field] <= 0):
            raise GovernanceError(field + " must be a positive integer")
    for field in ("explicit", "clean_edit"):
        if field in metadata and not isinstance(metadata[field], bool):
            raise GovernanceError(field + " must be boolean")
    if "energy" in metadata and (
            isinstance(metadata["energy"], bool) or
            not isinstance(metadata["energy"], (int, float)) or
            not 0 <= metadata["energy"] <= 100):
        raise GovernanceError("energy must be a number between 0 and 100")

def _normalise_source_url(value: str) -> str:
    """Canonicalise URL identity for duplicate detection without fetching it."""
    parsed = urlsplit(value)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise GovernanceError("source_url must be HTTPS")
    try:
        port = parsed.port
    except ValueError as exc:
        raise GovernanceError("source_url has an invalid port") from exc
    host = parsed.hostname.encode("idna").decode("ascii").lower()
    if port in (None, 443):
        authority = host
    else:
        authority = f"{host}:{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"
    return f"https://{authority}{path}?{parsed.query}"

@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    asset_id: str
    reason_codes: tuple[str, ...]
    checked_at: str
    rights_record_id: str | None = None
    file_sha256: str | None = None


class ContentGovernanceStore:
    """SQLite-backed local content approval registry.

    Use the same persistent SQLite file as the automation store if desired.
    Existing tracks/news remain ineligible until they are explicitly registered
    here and receive current, matching rights/editorial approvals.
    """

    ASSET_TYPES = {"music", "news", "continuity"}
    RIGHTS_USES = {"linear_radio", "online_simulcast", "on_demand", "promotion"}

    def __init__(self, database: str | Path, media_root: str | Path,
                 initialize_schema: bool = True):
        self.database = Path(database)
        self.media_root = Path(media_root).resolve()
        if initialize_schema:
            self.database.parent.mkdir(parents=True, exist_ok=True)
            self.media_root.mkdir(parents=True, exist_ok=True)
            self._init_schema()

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _init_schema(self) -> None:
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS content_assets(
              asset_id TEXT PRIMARY KEY, asset_type TEXT NOT NULL,
              media_path TEXT NOT NULL, sha256 TEXT NOT NULL,
              metadata_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'quarantined',
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS content_rights(
              rights_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES content_assets(asset_id),
              rights_holder TEXT NOT NULL, evidence_ref TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
              permitted_uses_json TEXT NOT NULL, territories_json TEXT NOT NULL,
              valid_from TEXT NOT NULL, valid_until TEXT NOT NULL,
              status TEXT NOT NULL, restrictions TEXT NOT NULL DEFAULT '',
              reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_content_rights_asset ON content_rights(asset_id,status);
            CREATE TABLE IF NOT EXISTS news_sources(
              source_id TEXT PRIMARY KEY, publisher TEXT NOT NULL, canonical_domain TEXT NOT NULL,
              official_url TEXT NOT NULL, source_type TEXT NOT NULL,
              identity_verified INTEGER NOT NULL, reuse_basis TEXT NOT NULL,
              attribution TEXT NOT NULL DEFAULT '', reviewer TEXT NOT NULL,
              reviewed_at TEXT NOT NULL, review_expires_at TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS news_items(
              news_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES content_assets(asset_id),
              headline_ml TEXT NOT NULL, script_ml TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES news_sources(source_id),
              source_url TEXT NOT NULL, source_published_at TEXT, retrieved_at TEXT NOT NULL,
              evidence_ref TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
              editorial_status TEXT NOT NULL DEFAULT 'pending',
              editor TEXT, editorially_verified_at TEXT, audio_reviewed INTEGER NOT NULL DEFAULT 0,
              audio_reviewer TEXT, duplicate_of TEXT, correction_of TEXT,
              scheduled_start TEXT, scheduled_end TEXT, expires_at TEXT,
              created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_news_source_url ON news_items(source_url);
            CREATE TABLE IF NOT EXISTS governance_audit(
              event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, entity_id TEXT NOT NULL,
              actor TEXT NOT NULL, occurred_at TEXT NOT NULL, details_json TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS governance_audit_no_update
            BEFORE UPDATE ON governance_audit
            BEGIN SELECT RAISE(ABORT, 'governance audit is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS governance_audit_no_delete
            BEFORE DELETE ON governance_audit
            BEGIN SELECT RAISE(ABORT, 'governance audit is append-only'); END;
            """)

    def _media(self, relative_path: str) -> tuple[Path, str]:
        relative_path = _text(relative_path, "media_path", 500)
        relative = Path(relative_path)
        if relative.is_absolute() or not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
            raise GovernanceError("media_path must be a safe relative path")

        # Resolve the configured root once, then reopen every component from /
        # with O_NOFOLLOW. Traversal and hashing remain anchored to descriptors,
        # so replacing a checked path with a symlink cannot redirect the read.
        descriptors: list[int] = []
        try:
            root_fd = _open_directory_chain(self.media_root)
            descriptors.append(root_fd)
            parent_fd = root_fd
            directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            for component in relative.parts[:-1]:
                parent_fd = os.open(component, directory_flags, dir_fd=parent_fd)
                descriptors.append(parent_fd)
            media_fd = os.open(
                relative.parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
                dir_fd=parent_fd,
            )
            descriptors.append(media_fd)
            digest = _sha256_descriptor(media_fd)
        except GovernanceError:
            raise
        except (OSError, ValueError) as exc:
            raise GovernanceError("media file is unavailable, contains symlinks or has an unsafe path") from exc
        finally:
            for descriptor in reversed(descriptors):
                try:
                    os.close(descriptor)
                except OSError:
                    pass

        # Keep the stable, root-relative catalogue path. The bytes hashed above
        # came from the same no-follow descriptor that was validated with fstat.
        return self.media_root.joinpath(*relative.parts), digest

    def _audit(self, db, event_type: str, entity_id: str, actor: str, details: dict) -> None:
        db.execute(
            "INSERT INTO governance_audit VALUES(?,?,?,?,?,?)",
            (str(uuid.uuid4()), event_type, entity_id, _text(actor, "actor", 128),
             _now(), json.dumps(details, ensure_ascii=False, sort_keys=True)),
        )

    def register_asset(self, asset_type: str, media_path: str, metadata: dict,
                       actor: str, asset_id: str | None = None) -> dict:
        if asset_type not in self.ASSET_TYPES:
            raise GovernanceError("asset_type must be music, news or continuity")
        _validate_metadata(asset_type, metadata)
        path, digest = self._media(media_path)
        item_id = _identifier(asset_id, "asset_id")
        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute(
                "SELECT asset_id FROM content_assets WHERE sha256=? ORDER BY asset_id LIMIT 1",
                (digest,),
            ).fetchone()
            if duplicate:
                raise GovernanceError("duplicate_media_sha256:" + duplicate["asset_id"])
            db.execute("""INSERT INTO content_assets
                (asset_id,asset_type,media_path,sha256,metadata_json,state,created_at,updated_at)
                VALUES(?,?,?,?,?,'quarantined',?,?)""",
                (item_id, asset_type, str(path.relative_to(self.media_root)),
                 digest, json.dumps(metadata, ensure_ascii=False, sort_keys=True), now, now))
            self._audit(db, "asset.registered", item_id, actor, {"sha256": digest, "state": "quarantined"})
        return {"asset_id": item_id, "sha256": digest, "state": "quarantined"}

    def add_rights(self, asset_id: str, rights_holder: str, evidence_ref: str,
                   evidence_sha256: str, permitted_uses: Iterable[str], territories: Iterable[str],
                   valid_from: str, valid_until: str, reviewer: str,
                   status: str = "pending", restrictions: str = "",
                   rights_id: str | None = None) -> str:
        holder = _text(rights_holder, "rights_holder")
        evidence = _text(evidence_ref, "evidence_ref")
        digest = _text(evidence_sha256, "evidence_sha256", 64).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise GovernanceError("evidence_sha256 must be a 64-character SHA-256 hex digest")
        try:
            raw_uses, raw_territories = list(permitted_uses), list(territories)
        except TypeError as exc:
            raise GovernanceError("permitted_uses and territories must be iterable values") from exc
        if any(not isinstance(value, str) for value in raw_uses):
            raise GovernanceError("permitted_uses must contain strings")
        if any(not isinstance(value, str) for value in raw_territories):
            raise GovernanceError("territories must contain ISO country-code strings")
        uses = sorted(set(raw_uses))
        places = sorted({value.upper() for value in raw_territories})
        if not uses or not set(uses).issubset(self.RIGHTS_USES):
            raise GovernanceError("permitted_uses contains an unsupported or missing use")
        if not places or any(not re.fullmatch(r"[A-Z]{2}", place) for place in places):
            raise GovernanceError("territories must contain ISO 3166-1 alpha-2 codes")
        if not isinstance(restrictions, str) or len(restrictions) > 2000:
            raise GovernanceError("restrictions must be a string up to 2000 characters")
        start, end = _aware(valid_from, "valid_from"), _aware(valid_until, "valid_until")
        if end <= start:
            raise GovernanceError("valid_until must be after valid_from")
        if status not in {"pending", "approved", "rejected", "expired", "revoked", "needs_review"}:
            raise GovernanceError("invalid rights status")
        if status == "approved":
            _text(reviewer, "reviewer", 128)
        item_id = _identifier(rights_id, "rights_id")
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM content_assets WHERE asset_id=?", (asset_id,)).fetchone():
                raise GovernanceError("unknown asset_id")
            db.execute("""INSERT INTO content_rights VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, asset_id, holder, evidence, digest, json.dumps(uses),
                 json.dumps(places), start.isoformat(), end.isoformat(), status,
                 restrictions[:2000], _text(reviewer, "reviewer", 128), _now()))
            self._audit(db, "rights.recorded", asset_id, reviewer,
                        {"rights_id": item_id, "status": status, "uses": uses, "territories": places})
        return item_id

    def set_rights_status(self, rights_id: str, status: str, actor: str) -> None:
        if status not in {"pending", "approved", "rejected", "expired", "revoked", "needs_review"}:
            raise GovernanceError("invalid rights status")
        with self._connect() as db:
            row = db.execute("SELECT asset_id FROM content_rights WHERE rights_id=?", (rights_id,)).fetchone()
            if not row:
                raise GovernanceError("unknown rights_id")
            db.execute("UPDATE content_rights SET status=?, reviewer=?, reviewed_at=? WHERE rights_id=?",
                       (status, _text(actor, "actor", 128), _now(), rights_id))
            db.execute("UPDATE content_assets SET state='quarantined',updated_at=? WHERE asset_id=?",
                       (_now(), row["asset_id"]))
            self._audit(db, "rights.status_changed", row["asset_id"], actor,
                        {"rights_id": rights_id, "status": status})

    def eligibility(self, asset_id: str, territory: str, use: str,
                    at: str | None = None, update_asset_state: bool = True) -> Eligibility:
        """Check eligibility; release audits disable persistence to remain read-only."""
        checked = _aware(at, "at") if at else datetime.now(timezone.utc)
        reasons: list[str] = []
        with self._connect() as db:
            asset = db.execute("SELECT * FROM content_assets WHERE asset_id=?", (asset_id,)).fetchone()
            if not asset:
                return Eligibility(False, asset_id, ("asset_not_registered",), checked.isoformat())
            try:
                path, current_hash = self._media(asset["media_path"])
                if current_hash != asset["sha256"]:
                    reasons.append("asset_hash_mismatch")
            except (GovernanceError, OSError):
                current_hash = None
                reasons.append("asset_file_unavailable")
            rights = db.execute(
                "SELECT * FROM content_rights WHERE asset_id=? AND status='approved' ORDER BY reviewed_at DESC",
                (asset_id,),
            ).fetchall()
            matched = None
            for row in rights:
                if checked < _aware(row["valid_from"], "valid_from") or checked >= _aware(row["valid_until"], "valid_until"):
                    continue
                if territory.upper() not in json.loads(row["territories_json"]):
                    continue
                if use not in json.loads(row["permitted_uses_json"]):
                    continue
                matched = row
                break
            if matched is None:
                reasons.append("no_current_matching_rights")
            if update_asset_state:
                if not reasons and matched:
                    db.execute("UPDATE content_assets SET state='approved',updated_at=? WHERE asset_id=?",
                               (_now(), asset_id))
                elif asset["state"] != "quarantined":
                    db.execute("UPDATE content_assets SET state='quarantined',updated_at=? WHERE asset_id=?",
                               (_now(), asset_id))
            return Eligibility(not reasons, asset_id, tuple(reasons), checked.isoformat(),
                               matched["rights_id"] if matched else None, current_hash)

    def register_news_source(self, publisher: str, official_url: str, source_type: str,
                             identity_verified: bool, reuse_basis: str, reviewer: str,
                             review_expires_at: str, attribution: str = "",
                             source_id: str | None = None) -> str:
        publisher = _text(publisher, "publisher")
        url = _text(official_url, "official_url")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise GovernanceError("official_url must be an HTTPS URL")
        domain = parsed.hostname.lower()
        if not isinstance(identity_verified, bool):
            raise GovernanceError("identity_verified must be boolean")
        basis = _text(reuse_basis, "reuse_basis", 1000)
        expiry = _aware(review_expires_at, "review_expires_at")
        item_id = _identifier(source_id, "source_id")
        with self._connect() as db:
            db.execute("""INSERT INTO news_sources VALUES(?,?,?,?,?,?,?,?,?,?,?,1)""",
                (item_id, publisher, domain, url, _text(source_type, "source_type", 80),
                 int(identity_verified), basis, attribution[:1000], _text(reviewer, "reviewer", 128), _now(), expiry.isoformat()))
            self._audit(db, "news_source.registered", item_id, reviewer,
                        {"domain": domain, "identity_verified": identity_verified})
        return item_id

    def create_news_candidate(self, asset_id: str, headline_ml: str, script_ml: str,
                              source_id: str, source_url: str, retrieved_at: str,
                              evidence_ref: str, evidence_sha256: str,
                              source_published_at: str | None = None,
                              correction_of: str | None = None,
                              news_id: str | None = None) -> str:
        headline = _text(headline_ml, "headline_ml", 300)
        script = _text(script_ml, "script_ml", 12000)
        if not _is_malayalam_script(headline) or not _is_malayalam_script(script):
            raise GovernanceError("news headline and script must contain Malayalam script only")
        retrieved = _aware(retrieved_at, "retrieved_at")
        if source_published_at is None:
            raise GovernanceError("source_published_at is required for verified news")
        published = _aware(source_published_at, "source_published_at").isoformat()
        evidence = _text(evidence_ref, "evidence_ref")
        digest = _text(evidence_sha256, "evidence_sha256", 64).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise GovernanceError("evidence_sha256 must be a 64-character SHA-256 hex digest")
        url = _text(source_url, "source_url")
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment):
            raise GovernanceError("source_url must be HTTPS without credentials or fragments")
        item_id = _identifier(news_id, "news_id")
        with self._connect() as db:
            asset = db.execute("SELECT asset_type FROM content_assets WHERE asset_id=?", (asset_id,)).fetchone()
            source = db.execute("SELECT * FROM news_sources WHERE source_id=? AND enabled=1", (source_id,)).fetchone()
            if not asset or asset["asset_type"] != "news":
                raise GovernanceError("news candidate requires a registered news audio asset")
            if not source:
                raise GovernanceError("news source is not registered and enabled")
            source_host = source["canonical_domain"].lower()
            candidate_host = parsed.hostname.lower()
            if candidate_host != source_host and not candidate_host.endswith("." + source_host):
                raise GovernanceError("source_url host does not match the registered source domain")
            canonical_url = _normalise_source_url(url)
            duplicate = None
            normalized = _normalise_headline(headline)
            for existing in db.execute("SELECT news_id,source_url,headline_ml FROM news_items"):
                if (_normalise_source_url(existing["source_url"]) == canonical_url or
                        _normalise_headline(existing["headline_ml"]) == normalized):
                    duplicate = existing
                    break
            if duplicate and (not correction_of or duplicate["news_id"] != correction_of):
                raise GovernanceError("possible_duplicate:" + duplicate["news_id"])
            if correction_of and not db.execute(
                "SELECT 1 FROM news_items WHERE news_id=?", (correction_of,)
            ).fetchone():
                raise GovernanceError("correction_of must reference an existing news item")
            db.execute("""INSERT INTO news_items
                (news_id,asset_id,headline_ml,script_ml,source_id,source_url,source_published_at,
                 retrieved_at,evidence_ref,evidence_sha256,correction_of,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, asset_id, headline, script, source_id, url, published,
                 retrieved.isoformat(), evidence, digest, correction_of, _now()))
            self._audit(db, "news.candidate_created", item_id, "ingest",
                        {"source_id": source_id, "source_published_at": published, "correction_of": correction_of})
        return item_id

    def approve_news(self, news_id: str, editor: str, audio_reviewer: str,
                     scheduled_start: str, scheduled_end: str,
                     expires_at: str | None = None) -> None:
        start, end = _aware(scheduled_start, "scheduled_start"), _aware(scheduled_end, "scheduled_end")
        if end <= start:
            raise GovernanceError("scheduled_end must be after scheduled_start")
        expiry = _aware(expires_at, "expires_at") if expires_at else end
        if expiry <= start:
            raise GovernanceError("expires_at must be after scheduled_start")
        editor, listener = _text(editor, "editor", 128), _text(audio_reviewer, "audio_reviewer", 128)
        if editor.casefold() == listener.casefold():
            raise GovernanceError("editor and audio_reviewer must be different people")
        with self._connect() as db:
            row = db.execute("""SELECT n.*,s.identity_verified,s.reuse_basis,s.review_expires_at,s.enabled
                FROM news_items n JOIN news_sources s ON s.source_id=n.source_id WHERE n.news_id=?""",
                (news_id,)).fetchone()
            if not row:
                raise GovernanceError("unknown news_id")
            if not row["identity_verified"] or not row["enabled"]:
                raise GovernanceError("news source identity is not verified or source is disabled")
            if not row["reuse_basis"].strip():
                raise GovernanceError("news source reuse/broadcast basis is missing")
            if datetime.now(timezone.utc) >= _aware(row["review_expires_at"], "review_expires_at"):
                raise GovernanceError("news source registry review has expired")
            if not row["evidence_ref"] or not row["evidence_sha256"]:
                raise GovernanceError("news evidence is incomplete")
            if not _is_malayalam_script(row["headline_ml"]) or not _is_malayalam_script(row["script_ml"]):
                raise GovernanceError("news is not Malayalam-script compliant")
            if row["correction_of"]:
                db.execute("UPDATE news_items SET editorial_status='corrected' WHERE news_id=?",
                           (row["correction_of"],))
                self._audit(db, "news.corrected", row["correction_of"], editor,
                            {"replacement_news_id": news_id})
            db.execute("""UPDATE news_items SET editorial_status='approved',editor=?,editorially_verified_at=?,
                audio_reviewed=1,audio_reviewer=?,scheduled_start=?,scheduled_end=?,expires_at=? WHERE news_id=?""",
                (editor, _now(), listener, start.isoformat(), end.isoformat(), expiry.isoformat(), news_id))
            self._audit(db, "news.editorially_approved", news_id, editor,
                        {"audio_reviewed": True, "audio_reviewer": listener,
                         "scheduled_start": start.isoformat(), "scheduled_end": end.isoformat()})

    def withdraw_news(self, news_id: str, actor: str, reason: str) -> None:
        reason = _text(reason, "reason", 1000)
        with self._connect() as db:
            row = db.execute("SELECT news_id FROM news_items WHERE news_id=?", (news_id,)).fetchone()
            if not row:
                raise GovernanceError("unknown news_id")
            db.execute("UPDATE news_items SET editorial_status='withdrawn' WHERE news_id=?",
                       (news_id,))
            self._audit(db, "news.withdrawn", news_id, actor, {"reason": reason})

    def news_eligibility(self, news_id: str, territory: str = "IN",
                         at: str | None = None, check_schedule: bool = True,
                         update_asset_state: bool = True) -> Eligibility:
        checked = _aware(at, "at") if at else datetime.now(timezone.utc)
        with self._connect() as db:
            row = db.execute("""SELECT n.*,s.identity_verified,s.reuse_basis,s.review_expires_at,s.enabled
                FROM news_items n JOIN news_sources s ON s.source_id=n.source_id WHERE n.news_id=?""",
                (news_id,)).fetchone()
        if not row:
            return Eligibility(False, news_id, ("news_not_registered",), checked.isoformat())
        reasons = []
        if row["editorial_status"] != "approved" or not row["editor"]:
            reasons.append("editorial_approval_missing")
        if not row["audio_reviewed"] or not row["audio_reviewer"]:
            reasons.append("human_audio_review_missing")
        if row["source_published_at"] is None:
            reasons.append("source_publication_timestamp_unknown")
        if not row["identity_verified"] or not row["enabled"]:
            reasons.append("news_source_not_verified")
        if not row["reuse_basis"].strip():
            reasons.append("news_reuse_basis_missing")
        if checked >= _aware(row["review_expires_at"], "review_expires_at"):
            reasons.append("news_source_review_expired")
        if row["expires_at"] and checked >= _aware(row["expires_at"], "expires_at"):
            reasons.append("news_item_expired")
        if check_schedule:
            if row["scheduled_start"] and checked < _aware(row["scheduled_start"], "scheduled_start"):
                reasons.append("news_not_yet_scheduled")
            if row["scheduled_end"] and checked >= _aware(row["scheduled_end"], "scheduled_end"):
                reasons.append("news_schedule_ended")
        asset_result = self.eligibility(row["asset_id"], territory, "linear_radio", checked.isoformat(),
                                             update_asset_state=update_asset_state)
        reasons.extend(asset_result.reason_codes)
        return Eligibility(not reasons, news_id, tuple(dict.fromkeys(reasons)), checked.isoformat(),
                           asset_result.rights_record_id, asset_result.file_sha256)

    def audit_catalogue(self, territory: str = "IN", at: str | None = None) -> dict:
        """Audit every enabled Part 4 track/news item before a production release."""
        checked_at = _aware(at, "at") if at else datetime.now(timezone.utc)
        failures = []
        checked = []
        try:
            with self._connect() as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
                required = {"tracks", "news", "content_assets", "content_rights",
                            "news_sources", "news_items"}
                if not required.issubset(tables):
                    return {"ok": False, "checked": 0, "failures": [
                        {"asset_id": None, "reason_codes": ["content_governance_schema_unavailable"]}]}
                tracks = db.execute("SELECT id,path FROM tracks WHERE enabled=1 ORDER BY id").fetchall()
                news = db.execute("SELECT id,media_path FROM news WHERE enabled=1 ORDER BY id").fetchall()
                registered_assets = db.execute(
                    "SELECT asset_id,sha256 FROM content_assets ORDER BY asset_id"
                ).fetchall()
                digest_counts: dict[str, int] = {}
                for registered in registered_assets:
                    digest_counts[registered["sha256"]] = digest_counts.get(registered["sha256"], 0) + 1
                duplicate_asset_ids = {
                    registered["asset_id"] for registered in registered_assets
                    if digest_counts[registered["sha256"]] > 1
                }
        except (sqlite3.Error, OSError):
            return {"ok": False, "checked": 0, "failures": [
                {"asset_id": None, "reason_codes": ["automation_catalogue_unavailable"]}]}
        if not tracks and not news:
            failures.append({"asset_id": None, "reason_codes": ["no_enabled_catalogue_assets"]})
        for track in tracks:
            result = self.eligibility(track["id"], territory, "linear_radio", checked_at.isoformat(),
                                          update_asset_state=False)
            with self._connect() as db:
                asset = db.execute("SELECT media_path FROM content_assets WHERE asset_id=?",
                                   (track["id"],)).fetchone()
            reasons = list(result.reason_codes)
            if not asset:
                reasons.append("asset_not_registered")
            elif asset["media_path"] != track["path"]:
                reasons.append("asset_path_mismatch")
            if track["id"] in duplicate_asset_ids:
                reasons.append("duplicate_media_sha256")
            item = {"asset_id": track["id"], "kind": "music", "path": track["path"],
                    "reason_codes": list(dict.fromkeys(reasons))}
            checked.append(item)
            if item["reason_codes"]:
                failures.append(item)
        for item in news:
            with self._connect() as db:
                record = db.execute("""SELECT a.asset_id,a.media_path FROM news_items n
                    JOIN content_assets a ON a.asset_id=n.asset_id WHERE n.news_id=?""",
                    (item["id"],)).fetchone()
            result = self.news_eligibility(item["id"], territory, checked_at.isoformat(),
                                           check_schedule=False, update_asset_state=False)
            reasons = list(result.reason_codes)
            if not record:
                reasons.append("news_editorial_record_missing")
            elif record["media_path"] != item["media_path"]:
                reasons.append("asset_path_mismatch")
            elif record["asset_id"] in duplicate_asset_ids:
                reasons.append("duplicate_media_sha256")
            checked_item = {"asset_id": item["id"], "kind": "news",
                            "path": item["media_path"],
                            "reason_codes": list(dict.fromkeys(reasons))}
            checked.append(checked_item)
            if checked_item["reason_codes"]:
                failures.append(checked_item)
        return {"ok": not failures, "checked": len(checked),
                "failures": failures, "checked_assets": checked,
                "territory": territory.upper(), "checked_at": checked_at.isoformat()}

    def decision_eligibility(self, decision, territory: str = "IN",
                             at: str | None = None) -> Eligibility:
        """Validate one planner decision immediately before audio handoff.

        Music/continuity IDs must equal registered asset IDs. News decisions use
        the registered news_id and additionally require editorial/audio review.
        This helper is not automatically called by the current playout process;
        Part 4 must wire it into its final pre-decoder/pre-handoff gate.
        """
        kind = getattr(decision, "kind", None)
        item_id = getattr(decision, "item_id", None)
        if not isinstance(item_id, str) or not item_id:
            return Eligibility(False, "unknown", ("invalid_play_decision",), _now())
        decision_path = getattr(decision, "media_path", None)
        if not isinstance(decision_path, str) or not decision_path:
            return Eligibility(False, item_id, ("invalid_decision_media_path",), _now())
        with self._connect() as db:
            if kind == "news":
                row = db.execute("""SELECT a.asset_id,a.media_path FROM news_items n
                    JOIN content_assets a ON a.asset_id=n.asset_id WHERE n.news_id=?""",
                    (item_id,)).fetchone()
            elif kind in {"music", "fallback", "continuity"}:
                row = db.execute("SELECT asset_id,media_path FROM content_assets WHERE asset_id=?",
                                 (item_id,)).fetchone()
            else:
                return Eligibility(False, item_id, ("unsupported_content_kind",), _now())
        if not row:
            return Eligibility(False, item_id, ("asset_not_registered",), _now())
        if Path(decision_path).as_posix() != row["media_path"]:
            return Eligibility(False, item_id, ("asset_path_mismatch",), _now())
        if kind == "news":
            return self.news_eligibility(item_id, territory, at)
        return self.eligibility(item_id, territory, "linear_radio", at)

    def audit_events(self, limit: int = 100) -> list[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise GovernanceError("limit must be between 1 and 500")
        with self._connect() as db:
            rows = db.execute("SELECT * FROM governance_audit ORDER BY occurred_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
