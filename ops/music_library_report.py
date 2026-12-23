#!/usr/bin/env python3
"""Build a read-only, rights-aware RF983 music-library readiness report.

This tool inventories existing catalogue records and media. It never ingests,
renames, transcodes, deletes, approves or schedules an asset.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
from catalogue_intelligence import audit_catalogue
from media_rights import audit_rights

LANGUAGES = {"ml", "ta", "hi", "en", "te"}
# Ingest profile proposal aligned with the existing Part 4 FFmpeg decode path.
SUPPORTED_CODECS = {"mp3", "aac", "flac", "vorbis", "opus", "pcm_s16le", "alac"}
SUPPORTED_SAMPLE_RATES = {44100, 48000}
LOSSY_CODECS = {"mp3", "aac", "vorbis", "opus"}


def _validated_music_path(path: object) -> tuple[PurePosixPath | None, str | None]:
    """Accept only canonical, relative POSIX paths below music/<language>/<category>/."""
    if not isinstance(path, str) or not path:
        return None, "missing_path"
    if "\\" in path or any(ord(char) < 32 or ord(char) == 127 for char in path):
        return None, "unsafe_music_path"
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None, "unsafe_music_path"
    candidate = PurePosixPath(path)
    if candidate.is_absolute() or len(parts) < 4 or parts[0] != "music":
        return None, "language_directory_mismatch"
    if parts[1] not in LANGUAGES:
        return None, "language_directory_mismatch"
    return candidate, None


def validate_track_metadata(track: dict) -> list[dict]:
    """Return stable findings for required metadata and safe language/path alignment."""
    findings = []
    track_id = str(track.get("id", "unknown"))[:120]

    def add(code: str, detail: str) -> None:
        findings.append({"severity": "error", "code": code,
                         "track_id": track_id, "detail": detail})

    for field in ("title", "artist", "category", "path"):
        value = track.get(field)
        if not isinstance(value, str) or not value.strip():
            add("missing_" + field, f"Track {field} is required and must be non-empty.")

    language = track.get("language")
    if not isinstance(language, str) or language not in LANGUAGES:
        add("unsupported_language", "Music language must be exactly one of ml, ta, hi, en or te.")

    path = track.get("path")
    if isinstance(path, str) and path.strip():
        parsed, path_error = _validated_music_path(path)
        if path_error == "unsafe_music_path":
            add("unsafe_music_path",
                "Music path must be canonical relative POSIX syntax without traversal, empty segments, backslashes or control characters.")
        elif path_error:
            add("language_directory_mismatch",
                "Music path must be music/<language-code>/<category>/<filename>.")
        elif parsed is not None and isinstance(language, str) and language in LANGUAGES:
            if parsed.parts[1] != language:
                add("language_path_conflict",
                    "Directory language does not match the catalogue language.")
            if parsed.parts[2] != track.get("category"):
                add("category_path_conflict",
                    "Music category directory does not match the catalogue category.")

    duration = track.get("duration_seconds")
    if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
        add("invalid_duration", "Track duration_seconds must be a positive integer.")
    return findings


def _read_tracks(database: Path) -> list[dict]:
    if not database.is_file():
        raise FileNotFoundError("automation database does not exist")
    uri = "file:" + quote(database.resolve().as_posix(), safe="/") + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            return [dict(row) for row in db.execute(
                "SELECT id,title,artist,language,category,path,duration_seconds,enabled "
                "FROM tracks ORDER BY language,title,id"
            )]
    except sqlite3.Error as exc:
        raise ValueError("automation database schema or integrity is invalid") from exc


def build_report(database: Path, media_root: Path, rights_registry: Path,
                 *, territory: str = "IN", timeout: int = 180,
                 max_files: int = 10000) -> dict:
    tracks = _read_tracks(database)
    catalogue = audit_catalogue(database, media_root, timeout=timeout, max_files=max_files)
    rights = audit_rights(database, rights_registry, territory=territory)
    findings = []
    enabled_tracks = [track for track in tracks if bool(track.get("enabled"))]
    if not enabled_tracks:
        findings.append({"severity": "error", "code": "empty_music_library",
                         "detail": "No enabled music tracks are present in the catalogue."})
    for track in tracks:
        if not bool(track.get("enabled")):
            continue
        findings.extend(validate_track_metadata(track))

    media_by_path = {item.get("path"): item for item in catalogue.get("files", [])}
    format_counts = {}
    language_counts = {code: 0 for code in ("ml", "ta", "hi", "en", "te")}
    track_rows = []
    for track in tracks:
        if not bool(track.get("enabled")):
            continue
        language = str(track.get("language") or "")
        if language in language_counts:
            language_counts[language] += 1
        media = media_by_path.get(track.get("path"), {})
        codec = media.get("codec")
        sample_rate = media.get("sample_rate")
        channels = media.get("channels")
        bit_rate = media.get("bit_rate")
        if codec:
            format_counts[codec] = format_counts.get(codec, 0) + 1
        if not media.get("ok"):
            findings.append({"severity": "error", "code": "track_media_not_decodable",
                             "track_id": str(track["id"]),
                             "detail": "Enabled music track has no successful full-decode inventory result."})
        if media.get("ok"):
            if codec not in SUPPORTED_CODECS:
                findings.append({"severity": "error", "code": "unsupported_codec",
                                 "track_id": str(track["id"]),
                                 "detail": "Decoded media codec is outside the approved ingest profile."})
            if sample_rate not in SUPPORTED_SAMPLE_RATES:
                findings.append({"severity": "error", "code": "unsupported_sample_rate",
                                 "track_id": str(track["id"]),
                                 "detail": "Sample rate must be 44100 or 48000 Hz."})
            if channels not in (1, 2):
                findings.append({"severity": "error", "code": "unsupported_channel_count",
                                 "track_id": str(track["id"]),
                                 "detail": "Music must be mono or stereo; multichannel assets require review."})
            if codec in LOSSY_CODECS and (not isinstance(bit_rate, int) or not 96000 <= bit_rate <= 320000):
                findings.append({"severity": "error", "code": "unsupported_bit_rate",
                                 "track_id": str(track["id"]),
                                 "detail": "Lossy source bitrate must be measurable and between 96 and 320 kbit/s."})
        track_rows.append({
            "track_id": str(track["id"]),
            "title": track.get("title"),
            "artist": track.get("artist"),
            "language": language or None,
            "category": track.get("category"),
            "path": track.get("path"),
            "duration_seconds": track.get("duration_seconds"),
            "sha256": media.get("sha256"),
            "codec": codec,
            "sample_rate": sample_rate,
            "channels": channels,
            "bit_rate": bit_rate,
            "technical_ok": bool(media.get("ok")) and codec in SUPPORTED_CODECS
                and sample_rate in SUPPORTED_SAMPLE_RATES and channels in (1, 2)
                and (codec not in LOSSY_CODECS or (isinstance(bit_rate, int) and 96000 <= bit_rate <= 320000)),
        })

    for language_code, count in language_counts.items():
        if count == 0:
            findings.append({"severity": "warning", "code": "language_inventory_empty",
                             "language": language_code,
                             "detail": "No enabled tracks are currently catalogued for this supported language."})
    findings.extend(catalogue.get("findings", []))
    findings.extend(rights.get("findings", []))
    errors = sum(item.get("severity") == "error" for item in findings)
    warnings = sum(item.get("severity") == "warning" for item in findings)
    ready = errors == 0 and bool(rights.get("ok")) and bool(catalogue.get("ok"))
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "territory": territory,
        "music_library_ready": ready,
        "broadcast_authorized": False,
        "summary": {
            "enabled_tracks": len(track_rows),
            "by_language": language_counts,
            "by_codec": dict(sorted(format_counts.items())),
            "byte_identical_duplicate_groups": catalogue.get("summary", {}).get("duplicate_groups", 0),
            "decoded_files": catalogue.get("summary", {}).get("decoded", 0),
            "decode_failed": catalogue.get("summary", {}).get("decode_failed", 0),
            "rights_errors": rights.get("summary", {}).get("errors", 0),
            "errors": errors,
            "warnings": warnings,
        },
        "tracks": track_rows,
        "findings": findings,
        "limitations": [
            "A passing report is a point-in-time technical and metadata check, not legal advice or broadcast authorisation.",
            "Rights evidence must be inspected by an authorised human; registry fields do not prove legal sufficiency.",
            "Language is operator-supplied metadata; this tool does not perform speech recognition.",
            "SHA-256 detects byte-identical duplicates, not alternate masters, remixes or acoustically similar recordings.",
            "Playlist rotation history and live listener delivery are separate Part 4 acceptance checks.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--media-root", required=True, type=Path)
    parser.add_argument("--rights-registry", required=True, type=Path)
    parser.add_argument("--territory", default="IN")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--max-files", type=int, default=10000)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    if args.timeout < 1 or args.max_files < 1:
        parser.error("timeout and max-files must be positive")
    try:
        report = build_report(args.database, args.media_root, args.rights_registry,
                              territory=args.territory, timeout=args.timeout,
                              max_files=args.max_files)
    except (OSError, ValueError) as exc:
        print(f"Music library report unavailable: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        args.json_out.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if report["music_library_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
