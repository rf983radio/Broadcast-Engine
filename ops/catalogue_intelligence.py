#!/usr/bin/env python3
"""Reconcile the RF983 media catalogue with decoded files, hashes and playlists."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from media_audit import EXTENSIONS, inspect_file


def _catalogue(database: Path) -> dict:
    if not database.is_file():
        raise FileNotFoundError("automation database does not exist")
    uri = "file:" + quote(database.resolve().as_posix(), safe="/") + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            tracks = [dict(row) for row in db.execute(
                "SELECT id,title,artist,language,category,path,duration_seconds,enabled FROM tracks"
            )]
            news = [dict(row) for row in db.execute(
                "SELECT id,title,media_path,language,duration_seconds,enabled FROM news"
            )]
            playlists = db.execute("SELECT id,name FROM playlists").fetchall()
            playlist_counts = db.execute("""
                SELECT p.id,p.name,COUNT(CASE WHEN t.enabled=1 THEN 1 END) AS enabled_tracks
                FROM playlists p
                LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id
                LEFT JOIN tracks t ON t.id=pt.track_id
                GROUP BY p.id,p.name ORDER BY p.name
            """).fetchall()
    except sqlite3.Error as exc:
        raise ValueError("automation database schema or integrity is invalid") from exc
    return {
        "tracks": tracks,
        "news": news,
        "playlists": [dict(row) for row in playlist_counts],
    }


def _safe_media(root: Path, relative: str) -> Path | None:
    if not isinstance(relative, str) or not relative.strip():
        return None
    candidate = Path(relative)
    if candidate.is_absolute():
        return None
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _file_signature(path: Path) -> tuple[int, int, int, int, int]:
    """Return identity and change metadata used to detect mutation during audit."""
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def audit_catalogue(database: Path, media_root: Path, *, timeout: int = 180,
                    max_files: int = 10000, duration_tolerance_seconds: float = 3.0) -> dict:
    root = media_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError("media root does not exist")
    if timeout < 1 or max_files < 1 or duration_tolerance_seconds < 0:
        raise ValueError("timeout and max_files must be positive; duration tolerance cannot be negative")

    catalogue = _catalogue(database)
    findings: list[dict] = []

    def add(severity: str, code: str, detail: str, path: str | None = None) -> None:
        item = {"severity": severity, "code": code, "detail": detail[:240]}
        if path is not None:
            item["path"] = path[:500]
        findings.append(item)

    references: dict[str, list[dict]] = defaultdict(list)
    for item in catalogue["tracks"]:
        relative = item["path"]
        safe = _safe_media(root, relative)
        if safe is None:
            add("error", "unsafe_track_path", "Track path is absolute, empty or escapes the media root.", str(relative))
            continue
        references[Path(os.path.normpath(relative)).as_posix()].append({
            "kind": "track", "id": item["id"], "duration_seconds": item["duration_seconds"],
            "enabled": bool(item["enabled"]),
        })
    for item in catalogue["news"]:
        relative = item["media_path"]
        safe = _safe_media(root, relative)
        if safe is None:
            add("error", "unsafe_news_path", "News path is absolute, empty or escapes the media root.", str(relative))
            continue
        references[Path(relative).as_posix()].append({
            "kind": "news", "id": item["id"], "enabled": bool(item["enabled"]),
        })
        if item["language"] != "ml":
            add("error", "non_malayalam_news", "News catalogue entry is not tagged Malayalam (ml).", str(relative))

    for relative, entries in references.items():
        target = _safe_media(root, relative)
        if target is None or not target.is_file() or target.stat().st_size <= 0:
            add("error", "missing_catalogue_media", "Catalogue entry points to missing or empty media.", relative)

    media_files: list[Path] = []
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs[:] = sorted(name for name in dirs
                         if not (current_path / name).is_symlink())
        for name in sorted(names):
            path = current_path / name
            if path.suffix.lower() in EXTENSIONS:
                media_files.append(path)
                if len(media_files) > max_files:
                    raise ValueError(f"media file count exceeds configured limit ({max_files})")
    media_files.sort(key=lambda path: path.relative_to(root).as_posix())

    file_results = []
    hashes: dict[str, list[str]] = defaultdict(list)
    duration_by_path: dict[str, float] = {}
    passed = failed = 0
    for path in media_files:
        relative = path.relative_to(root).as_posix()
        resolved = path.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            result = {"path": relative, "ok": False, "error": "symlink escapes media root"}
        else:
            try:
                before = _file_signature(resolved)
                raw_result = inspect_file(resolved, root, timeout)
                result = {
                    "path": relative,
                    "ok": bool(raw_result.get("ok")),
                    "duration_seconds": raw_result.get("duration_seconds"),
                    "codec": raw_result.get("codec"),
                    "sample_rate": raw_result.get("sample_rate"),
                    "channels": raw_result.get("channels"),
                    "bit_rate": raw_result.get("bit_rate"),
                    # Do not copy raw FFmpeg stderr: it may contain absolute host paths.
                    "error": None if raw_result.get("ok") else "media probe or full decode failed",
                }
                if before[2] <= 0:
                    raise OSError("empty media file")
                digest = _sha256(resolved)
                after = _file_signature(resolved)
                if before != after:
                    result["ok"] = False
                    result["error"] = "media file changed during audit"
                    result.pop("sha256", None)
                    add("error", "media_changed_during_audit",
                        "Media file identity, size or timestamps changed during probe/decode and hashing.", relative)
                else:
                    hashes[digest].append(relative)
                    result["sha256"] = digest
            except OSError:
                result = {
                    "path": relative,
                    "ok": False,
                    "error": "media file could not be inspected and hashed consistently",
                }
        file_results.append(result)
        if result.get("ok"):
            passed += 1
            if isinstance(result.get("duration_seconds"), (int, float)):
                duration_by_path[relative] = float(result["duration_seconds"])
        else:
            failed += 1
            add("error", "media_decode_failed", "Media probe or full decode failed.", relative)

    for relative in references:
        if relative in duration_by_path:
            actual = duration_by_path[relative]
            for entry in references[relative]:
                expected = entry.get("duration_seconds")
                if entry["kind"] == "track" and isinstance(expected, int):
                    tolerance = max(duration_tolerance_seconds, expected * 0.02)
                    if abs(actual - expected) > tolerance:
                        add("warning", "track_duration_mismatch",
                            f"Catalogue duration {expected}s differs from probed duration {actual:.3f}s.",
                            relative)

    duplicate_groups = []
    for digest, paths in sorted(hashes.items()):
        if len(paths) > 1:
            group = {"sha256": digest, "paths": sorted(paths)}
            duplicate_groups.append(group)
            add("warning", "duplicate_audio_content",
                f"{len(paths)} files have identical SHA-256 content; review before removing anything.",
                paths[0])

    orphan_files = sorted(
        path.relative_to(root).as_posix() for path in media_files
        if path.relative_to(root).as_posix() not in references
    )
    for relative in orphan_files:
        add("warning", "orphan_media_file",
            "Audio file is not referenced by a track or news catalogue entry.", relative)

    empty_playlists = []
    for playlist in catalogue["playlists"]:
        if int(playlist["enabled_tracks"]) == 0:
            empty_playlists.append(playlist["name"])
            add("warning", "empty_playlist", "Playlist has no enabled tracks.")

    errors = sum(item["severity"] == "error" for item in findings)
    warnings = sum(item["severity"] == "warning" for item in findings)
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": errors == 0,
        "summary": {
            "catalogue_tracks": len(catalogue["tracks"]),
            "catalogue_news_items": len(catalogue["news"]),
            "playlists": len(catalogue["playlists"]),
            "media_files": len(media_files),
            "decoded": passed,
            "decode_failed": failed,
            "duplicate_groups": len(duplicate_groups),
            "orphan_files": len(orphan_files),
            "empty_playlists": len(empty_playlists),
            "errors": errors,
            "warnings": warnings,
        },
        "duplicate_groups": duplicate_groups,
        "orphan_files": orphan_files,
        "empty_playlists": empty_playlists,
        "findings": findings,
        "files": file_results,
        "limitations": [
            "Duplicate hashes identify byte-identical files only; acoustically similar recordings are not detected.",
            "Duration comparison checks catalogue track duration only; it does not judge editorial trims or silence.",
            "Language tags are catalogue metadata, not automatic speech or language recognition.",
            "No files or catalogue records are changed or deleted by this audit.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="SQLite automation database")
    parser.add_argument("--media-root", required=True, help="Configured RF983 media root")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--max-files", type=int, default=10000)
    parser.add_argument("--duration-tolerance", type=float, default=3.0)
    parser.add_argument("--json-out")
    args = parser.parse_args()
    if args.timeout < 1 or args.max_files < 1 or args.duration_tolerance < 0:
        parser.error("timeout and max-files must be positive; duration-tolerance cannot be negative")
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        print("Media intelligence requires both ffprobe and ffmpeg on PATH.", file=sys.stderr)
        return 2
    try:
        report = audit_catalogue(Path(args.database), Path(args.media_root),
                                 timeout=args.timeout, max_files=args.max_files,
                                 duration_tolerance_seconds=args.duration_tolerance)
    except (OSError, ValueError) as exc:
        print(f"Media intelligence failed: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(rendered + "\\n", encoding="utf-8")
    print(rendered)
    return 1 if not report["ok"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
