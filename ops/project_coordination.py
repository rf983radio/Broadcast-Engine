"""Validate and summarize the eight-part RF983 project coordination snapshot.

This tool validates operator-supplied coordination metadata. It never reads GitHub,
checks CI itself, authorizes deployment, or grants a production launch decision.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MAX_REPORT_BYTES = 2 * 1024 * 1024
PARTS = {
    "part-1": "Cloudflare & Infrastructure",
    "part-2": "Website & Listener Experience",
    "part-3": "Music Library & Playlist Engine",
    "part-4": "Broadcast Engine & Continuous Audio Playout",
    "part-5": "Malayalam Newsroom & Content Governance",
    "part-6": "Station Scheduling & Broadcast Automation",
    "part-7": "Security & State Hardening",
    "part-8": "Integration, Operational Release Gates & Launch",
}
# Integration prerequisites follow the current owner-assigned eight-part split.
# This is a DAG for release acceptance, not a restriction on parallel development.
DEPENDENCIES = {
    "part-1": (),
    "part-2": ("part-1", "part-4"),
    "part-3": ("part-1", "part-5"),
    "part-4": ("part-1", "part-3", "part-5", "part-6"),
    "part-5": ("part-1",),
    "part-6": ("part-3", "part-5"),
    "part-7": ("part-1", "part-2", "part-3", "part-4", "part-5", "part-6"),
    "part-8": ("part-1", "part-2", "part-3", "part-4", "part-5", "part-6", "part-7"),
}
STATUSES = {"not_started", "in_progress", "blocked", "ready"}
PR_STATES = {"open", "merged", "closed"}
CI_STATES = {"not_run", "pending", "success", "failure"}
ACCEPTANCE_STATES = {"pending", "passed", "failed"}
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
PR_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*$")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _strict_keys(value: dict[str, Any], expected: set[str], label: str) -> None:
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"{label} fields are invalid")


def _timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be a timezone-aware ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _open_regular_input(path: Path) -> int:
    """Open an absolute file by walking directory descriptors without following symlinks."""
    if not path.is_absolute() or not path.name or any(part in {".", ".."} for part in path.parts[1:]):
        raise ValueError("input path must be an absolute normalized file path")
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if (not directory_flag or not nofollow_flag or not hasattr(os, "supports_dir_fd")
            or os.open not in os.supports_dir_fd):
        raise OSError("race-resistant input opening is unavailable on this platform")
    parent_fd = os.open(path.anchor, os.O_RDONLY | directory_flag)
    try:
        for component in path.parts[1:-1]:
            next_fd = os.open(component, os.O_RDONLY | directory_flag | nofollow_flag, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        return os.open(path.name, os.O_RDONLY | nofollow_flag | getattr(os, "O_NONBLOCK", 0), dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def _read_regular_json(path: Path) -> dict[str, Any]:
    descriptor = _open_regular_input(path)
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("input must be a regular file")
        if before.st_size > MAX_REPORT_BYTES:
            raise ValueError("input exceeds the 2 MiB limit")
        chunks = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(65536, MAX_REPORT_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_REPORT_BYTES:
                raise ValueError("input exceeds the 2 MiB limit")
        after = os.fstat(descriptor)
        before_state = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        after_state = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if before_state != after_state or total != before.st_size:
            raise ValueError("input changed while it was being read")
    finally:
        os.close(descriptor)
    try:
        value = json.loads(b"".join(chunks).decode("utf-8"), object_pairs_hook=_object_without_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("input is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("input must be a JSON object")
    return value

def validate_snapshot(snapshot: dict[str, Any], *, now: datetime | None = None,
                      max_age_hours: int = 24) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("validation clock must be timezone-aware")
    if type(max_age_hours) is not int or not 1 <= max_age_hours <= 168:
        raise ValueError("max_age_hours must be an integer between 1 and 168")

    _strict_keys(snapshot, {"schema_version", "generated_at", "project", "parts"}, "snapshot")
    if type(snapshot["schema_version"]) is not int or snapshot["schema_version"] != 2:
        raise ValueError("unsupported coordination schema_version")
    generated = _timestamp(snapshot["generated_at"], "generated_at")
    now_utc = now.astimezone(timezone.utc)
    if generated > now_utc + timedelta(seconds=60):
        raise ValueError("generated_at is too far in the future")
    if now_utc - generated > timedelta(hours=max_age_hours):
        raise ValueError("coordination snapshot is stale")

    project = snapshot["project"]
    _strict_keys(project, {"name", "timezone", "launch_target"}, "project")
    if project["name"] != "RF983 RADIO" or project["timezone"] != "Asia/Kolkata":
        raise ValueError("project identity or timezone does not match RF983 RADIO")
    if project["launch_target"] != "2026-12-26-night":
        raise ValueError("launch_target must be 2026-12-26-night")

    parts = snapshot["parts"]
    if not isinstance(parts, list) or len(parts) != len(PARTS):
        raise ValueError("exactly eight part reports are required")

    seen: set[str] = set()
    summaries = []
    part_status_by_id = {part["part_id"]: part.get("status") for part in parts if isinstance(part, dict) and isinstance(part.get("part_id"), str)}
    all_ready = True
    for index, part in enumerate(parts, start=1):
        _strict_keys(part, {"part_id", "title", "owner", "status", "updated_at",
                            "summary", "blockers", "dependencies", "pull_requests", "acceptance"},
                     f"part {index}")
        part_id = part["part_id"]
        if not isinstance(part_id, str) or part_id not in PARTS or part_id in seen:
            raise ValueError("part IDs must contain each of part-1 through part-8 exactly once")
        seen.add(part_id)
        if part["title"] != PARTS[part_id]:
            raise ValueError(f"{part_id} title does not match the master workstream")
        if not isinstance(part["owner"], str) or not part["owner"].strip():
            raise ValueError(f"{part_id} owner must be non-empty")
        if not isinstance(part["status"], str) or part["status"] not in STATUSES:
            raise ValueError(f"{part_id} status is invalid")
        updated = _timestamp(part["updated_at"], f"{part_id}.updated_at")
        if updated > generated:
            raise ValueError(f"{part_id} update postdates the snapshot")
        if generated - updated > timedelta(hours=max_age_hours):
            raise ValueError(f"{part_id} report is stale")
        if not isinstance(part["summary"], str) or not part["summary"].strip():
            raise ValueError(f"{part_id} summary must be non-empty")
        blockers = part["blockers"]
        if not isinstance(blockers, list) or any(not isinstance(x, str) or not x.strip() for x in blockers):
            raise ValueError(f"{part_id} blockers must be a list of non-empty strings")

        dependencies = part["dependencies"]
        if (not isinstance(dependencies, list)
                or any(not isinstance(dep, str) or dep not in PARTS for dep in dependencies)
                or len(dependencies) != len(set(dependencies))
                or part_id in dependencies):
            raise ValueError(f"{part_id} dependencies must be unique valid part IDs without self-dependencies")
        if set(dependencies) != set(DEPENDENCIES[part_id]):
            raise ValueError(f"{part_id} dependencies do not match the approved project dependency map")

        prs = part["pull_requests"]
        if not isinstance(prs, list):
            raise ValueError(f"{part_id} pull_requests must be a list")
        pr_summaries = []
        for pr in prs:
            _strict_keys(pr, {"url", "head_sha", "state", "ci"}, f"{part_id} pull request")
            if not isinstance(pr["url"], str) or not PR_URL_RE.fullmatch(pr["url"]):
                raise ValueError(f"{part_id} pull request URL is invalid")
            if not isinstance(pr["head_sha"], str) or not SHA_RE.fullmatch(pr["head_sha"]):
                raise ValueError(f"{part_id} pull request head_sha must be a full lowercase Git SHA")
            if (not isinstance(pr["state"], str) or pr["state"] not in PR_STATES
                    or not isinstance(pr["ci"], str) or pr["ci"] not in CI_STATES):
                raise ValueError(f"{part_id} pull request state or CI status is invalid")
            pr_summaries.append({"state": pr["state"], "ci": pr["ci"]})

        acceptance = part["acceptance"]
        _strict_keys(acceptance, {"status", "evidence"}, f"{part_id} acceptance")
        if not isinstance(acceptance["status"], str) or acceptance["status"] not in ACCEPTANCE_STATES:
            raise ValueError(f"{part_id} acceptance status is invalid")
        evidence = acceptance["evidence"]
        if not isinstance(evidence, list) or any(not isinstance(x, str) or not x.strip() for x in evidence):
            raise ValueError(f"{part_id} evidence must be a list of non-empty references")

        dependencies_ready = all(part_status_by_id.get(dependency) == "ready" for dependency in DEPENDENCIES[part_id])
        ready = (part["status"] == "ready" and not blockers and dependencies_ready
                 and acceptance["status"] == "passed" and bool(evidence)
                 and all(pr["ci"] == "success" and pr["state"] != "closed" for pr in prs))
        if part["status"] == "ready" and not ready:
            raise ValueError(f"{part_id} claims ready without complete acceptance, evidence, or successful PR checks")
        all_ready = all_ready and ready
        summaries.append({
            "part_id": part_id,
            "title": PARTS[part_id],
            "owner": part["owner"],
            "status": part["status"],
            "blocker_count": len(blockers),
            "dependencies": list(DEPENDENCIES[part_id]),
            "dependencies_ready": dependencies_ready,
            "pull_request_count": len(prs),
            "acceptance": acceptance["status"],
            "ready_by_report": ready,
        })

    if seen != set(PARTS):
        raise ValueError("all eight part IDs must be present")
    return {
        "schema_version": 1,
        "project": "RF983 RADIO",
        "generated_at": generated.isoformat(),
        "coordination_state": "ALL_PARTS_REPORTED_READY" if all_ready else "WORK_IN_PROGRESS",
        "launch_decision": "NOT_AUTHORIZED",
        "launch_decision_note": "This metadata summary cannot authorize production launch; use the independent production release gate and human approval.",
        "parts": summaries,
    }


def _write_atomic(path: Path, report: dict[str, Any]) -> None:
    if not path.is_absolute():
        raise ValueError("output path must be absolute")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="absolute path to the private eight-part status JSON")
    parser.add_argument("--output", required=True, help="absolute path for the redacted coordination summary")
    parser.add_argument("--max-age-hours", type=int, default=24)
    args = parser.parse_args(argv)
    try:
        snapshot = _read_regular_json(Path(args.input))
        summary = validate_snapshot(snapshot, max_age_hours=args.max_age_hours)
        _write_atomic(Path(args.output), summary)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"coordination validation failed: {exc}\n")
    print(f"{summary['coordination_state']}; launch_decision={summary['launch_decision']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
