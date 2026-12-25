#!/usr/bin/env python3
"""Read-only Part 7 release audit over the Part 2/Part 5 SQLite contract."""
from __future__ import annotations
import argparse, json, os, sqlite3, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "ops") not in sys.path: sys.path.insert(0, str(ROOT / "ops"))
from daily_operations_report import audit_news_schedule_approval_binding
from evidence_bundle_seal import _atomic_private_write, _open_root

def _aware(value, field):
    try: parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc: raise ValueError(f"{field}_timestamp_invalid") from exc
    if parsed.tzinfo is None: raise ValueError(f"{field}_timezone_missing")
    return parsed.astimezone(timezone.utc)

def classify_release(row, now):
    start = _aware(row["start_at"], "news_start")
    duration = row["duration_seconds"]
    if isinstance(duration, bool) or not isinstance(duration, int) or duration != 600: raise ValueError("news_duration_must_be_600_seconds")
    end = start + timedelta(seconds=duration)
    status, completed_at = row.get("playback_status"), row.get("completed_at")
    if status not in (None, "retry", "completed", "failed"): status = "unknown"
    if status == "completed":
        if not completed_at: state, blocker = "completion_record_incomplete", "completed_state_missing_timestamp"
        else:
            completed = _aware(completed_at, "completion")
            state, blocker = "playout_completed", None
            if completed < start: blocker = "completion_precedes_scheduled_start"
            if completed > now: blocker = "completion_timestamp_in_future"
    elif status == "failed": state, blocker = "playout_failed", "playout_terminal_failure"
    elif now >= end: state, blocker = "missed_or_unconfirmed", "slot_ended_without_completion"
    elif now >= start: state, blocker = "due_or_pending", None
    else: state, blocker = "scheduled", None
    return {"news_id": str(row["id"]), "state": state, "governance_state": "checked_separately",
            "playout_state": status or "not_attempted", "scheduled_start": start.isoformat(),
            "scheduled_end": end.isoformat(), "completion_recorded_at": completed_at,
            "blockers": [blocker] if blocker else []}

def build_report(database, *, at=None):
    now = _aware(at, "at") if at else datetime.now(timezone.utc)
    path = Path(database)
    if not path.is_file(): return {"ok": False, "state": "blocked", "error": "database_missing", "broadcast_authorized": False}
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"news", "news_play_state"}.issubset(tables):
                return {"ok": False, "state": "blocked", "error": "news_playout_schema_unavailable", "broadcast_authorized": False}
            rows = db.execute("""SELECT n.id,n.title,n.media_path,n.language,n.start_at,n.duration_seconds,
                s.status AS playback_status,s.completed_at FROM news n
                LEFT JOIN news_play_state s ON s.news_id=n.id
                WHERE n.enabled=1 ORDER BY n.start_at,n.id""").fetchall()
            approval = audit_news_schedule_approval_binding(path, rows, now) if rows else {"ok": True, "checked": 0, "failures": []}
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "state": "blocked", "error": "read_failed", "exception_type": type(exc).__name__, "broadcast_authorized": False}
    items = []
    for row in rows:
        try: item = classify_release(dict(row), now)
        except (ValueError, TypeError, KeyError) as exc:
            item = {"news_id": str(row["id"]), "state": "invalid_schedule",
                    "playout_state": row["playback_status"] or "not_attempted", "blockers": [str(exc)]}
        items.append(item)
    failures, global_approval_blockers = {}, []
    for failure in approval.get("failures", []):
        reasons = failure.get("reason_codes") or [failure.get("reason") or "news_governance_binding_failed"]
        failure_id = failure.get("id")
        if failure_id is None: global_approval_blockers.extend(reasons)
        else: failures.setdefault(str(failure_id), []).extend(reasons)
    if approval.get("ok") is not True and not global_approval_blockers and not failures:
        global_approval_blockers.append(approval.get("error") or "news_governance_approval_unavailable")
    for item in items:
        reasons = list(global_approval_blockers) + failures.get(item["news_id"], [])
        item["blockers"].extend(reason for reason in reasons if reason not in item["blockers"])
        item["governance_state"] = "approved_binding_passed" if not reasons and approval.get("ok") is True else "blocked_or_unavailable"
    blockers = sum(bool(item["blockers"]) for item in items)
    return {"schema_version": 1, "checked_at": now.isoformat(),
        "state": "blocked" if blockers or approval.get("ok") is not True else "clear",
        "ok": blockers == 0 and approval.get("ok") is True, "broadcast_authorized": False,
        "summary": {"enabled_news": len(items), "scheduled": sum(x["state"] == "scheduled" for x in items),
            "due_or_pending": sum(x["state"] == "due_or_pending" for x in items),
            "playout_completed": sum(x["state"] == "playout_completed" for x in items),
            "missed_or_unconfirmed": sum(x["state"] == "missed_or_unconfirmed" for x in items),
            "failed": sum(x["state"] == "playout_failed" for x in items), "items_with_blockers": blockers},
        "part5_approval_binding": approval, "items": items,
        "limitations": ["Read-only report; no schedule, governance or playback state is changed.",
            "A completed playout record is not proof of successful public listener decoding.",
            "No external source fetching, TTS, editorial approval, scheduling or broadcast authorization occurs.",
            "This snapshot does not replace the Part 5 launch gate or independent stream watchdog."]}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="/var/lib/rf983/automation.sqlite3")
    parser.add_argument("--at", help="Optional timezone-aware ISO-8601 test timestamp")
    parser.add_argument("--output", help="Optional private JSON report path; stdout by default")
    args = parser.parse_args()
    report = build_report(args.database, at=args.at)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        target = Path(args.output)
        if target.name in ("", ".", ".."):
            parser.error("--output must name a file inside an existing private directory")
        try:
            root_fd = _open_root(str(target.parent))
            try:
                _atomic_private_write(root_fd, target.name, rendered.encode("utf-8"))
            finally:
                os.close(root_fd)
        except (OSError, ValueError) as exc:
            parser.error(f"--output requires an existing operator-owned private directory: {exc}")
    else: sys.stdout.write(rendered)
    return 0 if report.get("ok") else 2

if __name__ == "__main__": raise SystemExit(main())
