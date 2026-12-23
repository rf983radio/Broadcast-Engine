#!/usr/bin/env python3
"""Read-only daily Part 5 operations gate and private JSON report."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "ops") not in sys.path:
    sys.path.insert(0, str(ROOT / "ops"))
from part5_launch_readiness import run_readiness


def _safe_path(path: Path, label: str) -> None:
    if not path.is_absolute():
        raise ValueError(f"{label}_must_be_absolute")
    for component in (path, *path.parents):
        if component.is_symlink():
            raise ValueError(f"{label}_must_not_contain_symlinks")


def _aware(value: str, field: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid_{field}_timestamp") from exc
    if result.tzinfo is None:
        raise ValueError(f"timezone_missing_{field}_timestamp")
    return result.astimezone(timezone.utc)


def audit_schedule(database: str | Path, media_root: str | Path,
                   at: str | None = None) -> dict:
    """Check enabled programme/news rows using a read-only SQLite connection."""
    db_path, media_path = Path(database), Path(media_root)
    if not db_path.is_file():
        return {"ok": False, "error": "database_missing"}
    if not media_path.is_dir():
        return {"ok": False, "error": "media_root_missing"}
    try:
        now = _aware(at, "at") if at else datetime.now(timezone.utc)
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"programmes", "news"}.issubset(tables):
                return {"ok": False, "error": "schedule_schema_unavailable"}
            programmes = db.execute(
                "SELECT id,title,start_at,end_at,timezone FROM programmes WHERE enabled=1"
            ).fetchall()
            news = db.execute(
                "SELECT id,title,media_path,language,start_at,duration_seconds FROM news WHERE enabled=1"
            ).fetchall()
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "error": "schedule_read_failed",
                "exception_type": type(exc).__name__}

    failures, warnings, windows = [], [], []
    for row in programmes:
        try:
            start, end = _aware(row["start_at"], "programme_start"), _aware(row["end_at"], "programme_end")
            if end <= start:
                raise ValueError("programme_end_not_after_start")
            try:
                ZoneInfo(row["timezone"])
            except (ZoneInfoNotFoundError, TypeError):
                raise ValueError("invalid_programme_timezone") from None
            windows.append((start, end, row["id"]))
        except (ValueError, TypeError) as exc:
            failures.append({"id": row["id"], "reason": str(exc)})
    windows.sort(key=lambda item: item[0])
    overlaps = []
    for index, current in enumerate(windows):
        for other in windows[index + 1:]:
            if other[0] >= current[1]:
                break
            overlaps.append({"programme_ids": [current[2], other[2]],
                             "severity": "blocker",
                             "detail": "enabled programme windows overlap; resolve the single-station schedule before release"})
    for row in news:
        try:
            start = _aware(row["start_at"], "news_start")
            duration = row["duration_seconds"]
            if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
                raise ValueError("invalid_news_duration")
            if row["language"] != "ml":
                raise ValueError("news_language_must_be_ml")
            relative = Path(row["media_path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("news_media_path_outside_media_root")
            candidate = (media_path / relative).resolve()
            candidate.relative_to(media_path.resolve())
            if not candidate.is_file() or candidate.stat().st_size <= 0:
                raise ValueError("news_media_missing_or_empty")
        except (ValueError, OSError, TypeError) as exc:
            failures.append({"id": row["id"], "reason": str(exc)})
    # A single-station playout cannot execute two enabled programme windows
    # simultaneously. Keep detailed overlap evidence, but make every unresolved
    # overlap a release-blocking schedule failure.
    failures.extend({
        "id": ",".join(str(value) for value in item["programme_ids"]),
        "reason": "programme_overlap_requires_operator_resolution",
    } for item in overlaps)
    return {
        "ok": not failures,
        "checked_at": now.isoformat(),
        "enabled_programmes": len(programmes),
        "enabled_news_items": len(news),
        "failures": failures,
        "overlaps": overlaps,
        "warnings": [item["detail"] for item in overlaps],
        "scope": "read-only schedule structure and news media-path check; unresolved programme overlaps block daily readiness",
    }


def build_daily_report(database: str | Path, media_root: str | Path,
                       rights_registry: str | Path, territory: str = "IN",
                       within_days: int = 14, at: str | None = None,
                       environ: dict[str, str] | None = None,
                       evidence_root: str | Path | None = None,
                       source_permissions_manifest: str = "source-permissions.json") -> dict:
    env = os.environ if environ is None else environ
    part5 = run_readiness(database, media_root, rights_registry, territory,
                          within_days, at, env, evidence_root,
                          source_permissions_manifest)
    schedule = audit_schedule(database, media_root, at)
    checks = {
        "part5_readiness": {"ok": part5.get("part5_ready") is True, "report": part5},
        "schedule_integrity": {"ok": schedule.get("ok") is True, "report": schedule},
    }
    ok = all(item["ok"] for item in checks.values())
    return {
        "schema_version": 1,
        "generated_at": (part5.get("checked_at") or datetime.now(timezone.utc).isoformat()),
        "ok": ok,
        "daily_operations_ready": ok,
        "broadcast_authorized": False,
        "decision": "DAILY_CHECKS_PASSED_REQUIRES_OPERATOR_AND_WHOLE_PROJECT_APPROVAL" if ok
                    else "BLOCKED_FIX_FAILED_CHECKS",
        "checks": checks,
        "limitations": [
            "Read-only report; it never starts, stops, restarts or authorises playout.",
            "Unresolved programme overlaps block daily readiness and must be corrected before release.",
            "Rights evidence, Malayalam editorial/audio approval and source permissions require human review.",
            "A passing daily report is not whole-project launch approval or proof of public listener audio.",
        ],
    }


def write_private_report(path: str | Path, report: dict) -> None:
    target = Path(path)
    _safe_path(target, "report_path")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe_path(parent, "report_directory")
    if not parent.is_dir():
        raise ValueError("report_parent_must_be_directory")
    if os.name == "posix":
        os.chmod(parent, 0o700)
    if target.exists() and not target.is_file():
        raise ValueError("report_target_must_be_regular_file")
    temp = target.with_name(target.name + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(temp, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
        if os.name == "posix":
            os.chmod(target, 0o600)
    finally:
        temp.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="/var/lib/rf983/automation.sqlite3")
    parser.add_argument("--media-root", default="/var/lib/rf983/media")
    parser.add_argument("--rights-registry", default="/etc/rf983/media-rights.json")
    parser.add_argument("--evidence-root", default="/var/lib/rf983/content-evidence")
    parser.add_argument("--source-permissions-manifest", default="source-permissions.json")
    parser.add_argument("--territory", default="IN")
    parser.add_argument("--within-days", type=int, default=14)
    parser.add_argument("--report", default="/var/lib/rf983/reports/daily-operations.json")
    parser.add_argument("--at", help="Timezone-aware ISO timestamp for controlled tests")
    args = parser.parse_args()
    report = build_daily_report(args.database, args.media_root, args.rights_registry,
                                args.territory, args.within_days, args.at,
                                evidence_root=args.evidence_root,
                                source_permissions_manifest=args.source_permissions_manifest)
    try:
        write_private_report(args.report, report)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}), file=sys.stderr)
        return 2
    print(json.dumps({"ok": report["ok"], "report": str(Path(args.report)),
                      "broadcast_authorized": False}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
