"""Read-only, fail-closed full-catalogue audio preflight.

This module never creates/migrates the automation database and never changes
catalogue rows. It validates enabled tracks/news and optionally a station intro.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from media_validation import inspect_media

NEWS_DURATION_SECONDS = 600
NEWS_DURATION_TOLERANCE_SECONDS = 2.0
TRACK_DURATION_TOLERANCE_SECONDS = 3.0


def _safe_media_path(root: Path, relative: str) -> Path:
    """Resolve a catalogue-relative path while rejecting traversal and symlinks."""
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("empty_media_path")
    candidate_part = Path(relative)
    if candidate_part.is_absolute() or any(part in ("", ".", "..") for part in candidate_part.parts):
        raise ValueError("unsafe_media_path")
    root_real = root.resolve(strict=True)
    candidate = root_real
    for part in candidate_part.parts:
        candidate = candidate / part
        try:
            if stat.S_ISLNK(candidate.lstat().st_mode):
                raise ValueError("symlink_media_path")
        except FileNotFoundError:
            raise ValueError("media_file_missing") from None
    resolved = candidate.resolve(strict=True)
    try:
        resolved.relative_to(root_real)
    except ValueError:
        raise ValueError("media_path_outside_root") from None
    if not resolved.is_file() or resolved.stat().st_size <= 0:
        raise ValueError("media_file_missing_or_empty")
    return resolved


def _read_catalogue(database: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read only enabled tracks and news using SQLite URI mode=ro."""
    if not database.is_file():
        raise ValueError("database_missing")
    uri = "file:" + quote(str(database.resolve()), safe="/") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if not {"tracks", "news"}.issubset(tables):
            raise ValueError("catalogue_schema_incomplete")
        tracks = [dict(row) for row in connection.execute(
            """SELECT id, language, path, duration_seconds
               FROM tracks WHERE enabled=1 ORDER BY id"""
        )]
        news = [dict(row) for row in connection.execute(
            """SELECT id, language, media_path AS path, duration_seconds
               FROM news WHERE enabled=1 ORDER BY id"""
        )]
        return tracks, news
    finally:
        connection.close()


def run_preflight(database: str | Path, media_root: str | Path, *,
                  intro_path: str | None = None,
                  decode_timeout: float = 1200.0) -> dict[str, Any]:
    """Validate every enabled catalogue asset and return a path-redacted report."""
    if (isinstance(decode_timeout, bool) or
            not isinstance(decode_timeout, (int, float)) or
            not math.isfinite(decode_timeout) or decode_timeout <= 0):
        raise ValueError("decode_timeout must be a finite positive number")
    db_path = Path(database)
    root = Path(media_root)
    rows: list[dict[str, Any]] = []
    database_read_only = True
    try:
        tracks, news = _read_catalogue(db_path)
        root.resolve(strict=True)
    except (OSError, sqlite3.Error, ValueError) as exc:
        reason = str(exc) if str(exc) in {
            "database_missing", "catalogue_schema_incomplete"
        } else "catalogue_unavailable"
        return {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "database_read_only": database_read_only,
            "ok": False,
            "summary": {"total": 0, "valid": 0, "invalid": 1},
            "assets": [{"kind": "catalogue", "id": None, "ok": False, "reason": reason}],
        }

    assets = [("music", item) for item in tracks] + [("news", item) for item in news]
    if intro_path is not None:
        assets.append(("intro", {"id": "station-intro", "path": intro_path,
                                 "language": None, "duration_seconds": None}))

    for kind, item in assets:
        result: dict[str, Any] = {
            "kind": kind,
            "id": str(item["id"]),
            "ok": False,
        }
        try:
            media = _safe_media_path(root, item["path"])
            if kind == "news":
                if item.get("language") != "ml":
                    raise ValueError("news_language_not_malayalam")
                if item.get("duration_seconds") != NEWS_DURATION_SECONDS:
                    raise ValueError("news_catalogue_duration_not_600_seconds")
                checked = inspect_media(
                    media, full_decode=True, decode_timeout=decode_timeout,
                    expected_duration_seconds=NEWS_DURATION_SECONDS,
                    duration_tolerance_seconds=NEWS_DURATION_TOLERANCE_SECONDS,
                )
            elif kind == "music":
                checked = inspect_media(
                    media, full_decode=True, decode_timeout=decode_timeout,
                    expected_duration_seconds=float(item["duration_seconds"]),
                    duration_tolerance_seconds=TRACK_DURATION_TOLERANCE_SECONDS,
                )
            else:
                checked = inspect_media(
                    media, full_decode=True, decode_timeout=decode_timeout,
                )
            result["ok"] = bool(checked.get("ok"))
            if not result["ok"]:
                result["reason"] = checked.get("reason", "media_validation_failed")
            else:
                result["codec"] = checked.get("codec")
                result["duration_seconds"] = checked.get("duration_seconds")
                result["full_decode"] = bool(checked.get("full_decode"))
        except (OSError, ValueError, TypeError, KeyError):
            result["reason"] = "asset_path_or_catalogue_invalid"
        rows.append(result)

    valid = sum(1 for row in rows if row["ok"])
    invalid = len(rows) - valid
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database_read_only": database_read_only,
        "ok": invalid == 0 and len(rows) > 0,
        "summary": {
            "total": len(rows), "valid": valid, "invalid": invalid,
            "music": len(tracks), "news": len(news),
            "intro_included": intro_path is not None,
        },
        "assets": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only full-file audio validation for the RF983 RADIO catalogue"
    )
    parser.add_argument("--database", required=True, help="Existing automation SQLite database")
    parser.add_argument("--media-root", required=True, help="Configured media root")
    parser.add_argument("--intro", help="Optional station-intro path relative to media root")
    parser.add_argument("--decode-timeout", type=float, default=1200.0)
    parser.add_argument("--report", help="Write JSON report to this path (stdout if omitted)")
    args = parser.parse_args(argv)
    try:
        report = run_preflight(
            args.database, args.media_root, intro_path=args.intro,
            decode_timeout=args.decode_timeout,
        )
    except ValueError:
        report = {
            "schema_version": 1, "ok": False,
            "summary": {"total": 0, "valid": 0, "invalid": 1},
            "assets": [{"kind": "preflight", "id": None, "ok": False,
                        "reason": "invalid_preflight_configuration"}],
        }
    rendered = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.report:
        destination = Path(args.report)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".tmp")
        temporary.write_text(rendered, encoding="utf-8")
        os.replace(temporary, destination)
    else:
        print(rendered, end="")
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
