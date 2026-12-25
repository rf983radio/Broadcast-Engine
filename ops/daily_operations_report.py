#!/usr/bin/env python3
"""Read-only daily Part 5 operations gate and private JSON report."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import sys
from datetime import datetime, timedelta, timezone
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
    approval_binding = audit_news_schedule_approval_binding(db_path, news, now)
    failures.extend({"id": item.get("id"), "reason": reason}
                    for item in approval_binding.get("failures", [])
                    for reason in item.get("reason_codes", [item.get("reason", "news_approval_binding_failed")]))
    if approval_binding.get("ok") is not True and approval_binding.get("failures") is None:
        failures.append({"id": None, "reason": approval_binding.get("error", "news_approval_binding_failed")})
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
        "news_approval_binding": approval_binding,
        "warnings": [item["detail"] for item in overlaps],
        "scope": "read-only schedule structure and news media-path check; unresolved programme overlaps block daily readiness",
    }



def audit_news_schedule_approval_binding(database: str | Path,
                                         operational_news: list[sqlite3.Row],
                                         checked_at: datetime) -> dict:
    """Require each enabled operational news slot to match its reviewed governance approval."""
    if not operational_news:
        return {"ok": True, "checked": 0, "failures": [],
                "scope": "no enabled operational news slots"}
    db_path = Path(database)
    failures = []
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            required = {"news_items", "content_assets", "news_sources", "governance_audit"}
            if not required.issubset(tables):
                return {"ok": False, "checked": 0,
                        "error": "news_governance_schedule_schema_unavailable",
                        "failures": [{"reason": "news_governance_schedule_schema_unavailable"}]}
            records = {}
            for item in operational_news:
                record = db.execute("""SELECT n.news_id,n.headline_ml,n.source_published_at,
                    n.retrieved_at,n.editorial_status,n.editor,n.editorially_verified_at,
                    n.audio_reviewed,n.audio_reviewer,n.scheduled_start,n.scheduled_end,
                    n.expires_at,n.asset_id,a.media_path,s.identity_verified,s.enabled,
                    s.reuse_basis,s.review_expires_at
                    FROM news_items n
                    JOIN content_assets a ON a.asset_id=n.asset_id
                    JOIN news_sources s ON s.source_id=n.source_id
                    WHERE n.news_id=?""", (item["id"],)).fetchone()
                approval_event = db.execute("""SELECT actor,occurred_at,details_json
                    FROM governance_audit
                    WHERE event_type='news.editorially_approved' AND entity_id=?
                    ORDER BY occurred_at DESC LIMIT 1""", (item["id"],)).fetchone()
                records[item["id"]] = (record, approval_event)
    except (sqlite3.Error, OSError):
        return {"ok": False, "checked": 0,
                "error": "news_governance_schedule_read_failed",
                "failures": [{"reason": "news_governance_schedule_read_failed"}]}

    for item in operational_news:
        pair = records.get(item["id"])
        reasons = []
        if pair is None or pair[0] is None:
            reasons.append("news_governance_approval_missing")
        else:
            record, approval_event = pair
            try:
                operational_start = _aware(item["start_at"], "news_start")
                duration = item["duration_seconds"]
                if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
                    raise ValueError("invalid_news_duration")
                operational_end = operational_start + timedelta(seconds=duration)
                approved_start = _aware(record["scheduled_start"], "approved_news_start")
                approved_end = _aware(record["scheduled_end"], "approved_news_end")
                if approved_start != operational_start:
                    reasons.append("operational_news_start_differs_from_approved_window")
                if approved_end != operational_end:
                    reasons.append("operational_news_duration_differs_from_approved_window")
                if record["media_path"] != item["media_path"]:
                    reasons.append("operational_news_media_differs_from_approved_asset")
                if item["title"] != record["headline_ml"]:
                    reasons.append("operational_news_headline_differs_from_reviewed_headline")
                if item["language"] != "ml":
                    reasons.append("operational_news_language_must_be_ml")
                if record["editorial_status"] != "approved" or not record["editor"]:
                    reasons.append("news_editorial_approval_missing")
                reviewed = None
                if not record["editorially_verified_at"]:
                    reasons.append("news_editorial_review_timestamp_missing")
                else:
                    reviewed = _aware(record["editorially_verified_at"], "editorial_review")
                    if reviewed > checked_at:
                        reasons.append("news_editorial_review_timestamp_in_future")
                    if reviewed > operational_start:
                        reasons.append("news_editorial_review_after_scheduled_start")
                if record["audio_reviewed"] != 1 or not record["audio_reviewer"]:
                    reasons.append("news_human_audio_review_missing")
                elif record["editor"] and record["editor"].casefold() == record["audio_reviewer"].casefold():
                    reasons.append("news_editor_and_audio_reviewer_must_be_independent")
                if record["identity_verified"] != 1 or record["enabled"] != 1:
                    reasons.append("news_source_not_verified_or_disabled")
                if not isinstance(record["reuse_basis"], str) or not record["reuse_basis"].strip():
                    reasons.append("news_source_reuse_basis_missing")
                source_review_expiry = _aware(record["review_expires_at"], "source_review_expiry")
                if checked_at >= source_review_expiry:
                    reasons.append("news_source_review_expired")
                elif source_review_expiry < approved_end:
                    reasons.append("news_source_review_expires_before_or_during_scheduled_slot")
                if not record["source_published_at"]:
                    reasons.append("news_source_publication_timestamp_missing")
                else:
                    published = _aware(record["source_published_at"], "source_publication")
                    retrieved = _aware(record["retrieved_at"], "news_retrieval")
                    if published > retrieved or retrieved > checked_at:
                        reasons.append("news_source_publication_or_retrieval_chronology_invalid")
                    if record["editorially_verified_at"] and reviewed < retrieved:
                        reasons.append("news_editorial_review_precedes_news_retrieval")
                if approval_event is None:
                    reasons.append("news_approval_audit_evidence_missing")
                else:
                    try:
                        event_time = _aware(approval_event["occurred_at"], "news_approval_audit")
                        event_details = json.loads(approval_event["details_json"])
                        if approval_event["actor"] != record["editor"]:
                            reasons.append("news_approval_audit_actor_mismatch")
                        if event_time > operational_start:
                            reasons.append("news_approval_audit_after_scheduled_start")
                        if reviewed is not None and event_time < reviewed:
                            reasons.append("news_approval_audit_precedes_editorial_review")
                        if not isinstance(event_details, dict):
                            reasons.append("news_approval_audit_details_malformed")
                        else:
                            required_audit_fields = {"audio_reviewed", "audio_reviewer", "scheduled_start", "scheduled_end"}
                            if set(event_details) != required_audit_fields:
                                reasons.append("news_approval_audit_details_incomplete")
                            if event_details.get("audio_reviewed") is not True:
                                reasons.append("news_approval_audit_audio_review_missing")
                            if event_details.get("audio_reviewer") != record["audio_reviewer"]:
                                reasons.append("news_approval_audit_audio_reviewer_mismatch")
                            try:
                                if _aware(event_details.get("scheduled_start"), "audit_scheduled_start") != approved_start:
                                    reasons.append("news_approval_audit_start_mismatch")
                                if _aware(event_details.get("scheduled_end"), "audit_scheduled_end") != approved_end:
                                    reasons.append("news_approval_audit_end_mismatch")
                            except (ValueError, TypeError):
                                reasons.append("news_approval_audit_schedule_details_invalid")
                    except (ValueError, TypeError, json.JSONDecodeError):
                        reasons.append("news_approval_audit_evidence_malformed")
                if not record["expires_at"]:
                    reasons.append("news_approval_expiry_missing")
                else:
                    expires = _aware(record["expires_at"], "news_expiry")
                    if expires < approved_end or checked_at >= expires:
                        reasons.append("news_approval_expires_before_or_during_scheduled_slot")
            except (ValueError, TypeError, AttributeError):
                reasons.append("news_approval_schedule_timestamp_invalid")
        if reasons:
            failures.append({"id": item["id"], "reason_codes": list(dict.fromkeys(reasons))})
    return {
        "ok": not failures, "checked": len(operational_news),
        "failures": failures,
        "scope": "operational news slots must match the exact human-approved governance headline, asset, UTC schedule window, editorial review, independent audio review and current source permission record"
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
