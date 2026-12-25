"""Fail-closed human authorization hold point for the RF983 launch candidate.

This validates a private owner-controlled approval record against fresh machine
acceptance and exact release revisions. It does not authenticate identities,
create approvals, or start services/broadcasting.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from launch_day_gate import _read_report, validate_launch_report

ROLES = {
    "release_owner",
    "host_operator",
    "broadcast_operator",
    "editorial_rights_approver",
    "independent_verifier",
}
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _time(value: object, label: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError(label + " timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(label + " timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(label + " timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def validate_authorization(
    acceptance: object,
    approval: object,
    *,
    expected_engine_commit: str,
    expected_website_commit: str,
    now: datetime | None = None,
    max_age_seconds: int = 7200,
    max_approval_age_seconds: int = 1800,
    future_skew_seconds: int = 60,
) -> dict:
    """Validate fresh acceptance plus five distinct human role approvals."""
    for name, value in (("engine", expected_engine_commit), ("website", expected_website_commit)):
        if not isinstance(value, str) or not SHA_RE.fullmatch(value):
            raise ValueError("expected " + name + " commit must be a full lowercase 40-character SHA")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or not 60 <= max_age_seconds <= 86400:
        raise ValueError("maximum evidence age must be between 60 and 86400 seconds")
    if isinstance(max_approval_age_seconds, bool) or not isinstance(max_approval_age_seconds, int) or not 60 <= max_approval_age_seconds <= 86400:
        raise ValueError("maximum approval age must be between 60 and 86400 seconds")
    if not isinstance(approval, dict):
        raise ValueError("approval record must be a JSON object")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("validator clock must include a timezone")
    current = current.astimezone(timezone.utc)

    machine = validate_launch_report(
        acceptance, now=current, max_age_seconds=max_age_seconds,
        future_skew_seconds=future_skew_seconds,
    )
    if machine["decision"] != "GO":
        raise ValueError("machine acceptance is NO_GO; human authorization is blocked")

    if set(approval) != {
        "schema_version", "decision", "generated_at", "expires_at",
        "acceptance_generated_at", "candidate", "approvals",
    }:
        raise ValueError("approval record fields are incomplete or unexpected")
    if type(approval["schema_version"]) is not int or approval["schema_version"] != 1:
        raise ValueError("approval record schema is unsupported")
    if approval["decision"] != "GO":
        raise ValueError("approval decision is not GO")

    generated = _time(approval["generated_at"], "approval generated_at")
    expires = _time(approval["expires_at"], "approval expires_at")
    acceptance_generated = _time(approval["acceptance_generated_at"], "acceptance_generated_at")
    if abs((acceptance_generated - _time(acceptance["generated_at"], "acceptance generated_at")).total_seconds()) > 1:
        raise ValueError("approval references a different acceptance report")
    if generated < acceptance_generated:
        raise ValueError("approval record predates the machine acceptance evidence")
    age = (current - generated).total_seconds()
    if age < -future_skew_seconds or age > max_approval_age_seconds:
        raise ValueError("approval record is future-dated or stale")
    if expires <= current or expires <= generated or expires - generated > timedelta(seconds=max_approval_age_seconds):
        raise ValueError("approval record is expired or has an excessive validity window")

    candidate = approval["candidate"]
    if not isinstance(candidate, dict) or set(candidate) != {"engine_commit", "website_commit"}:
        raise ValueError("approval candidate fields are invalid")
    if candidate["engine_commit"] != expected_engine_commit or candidate["website_commit"] != expected_website_commit:
        raise ValueError("approval does not match the exact expected release commits")

    rows = approval["approvals"]
    if not isinstance(rows, list) or len(rows) != len(ROLES):
        raise ValueError("all five required approval roles must be present exactly once")
    seen_roles: set[str] = set()
    seen_people: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"role", "approver", "decision", "approved_at"}:
            raise ValueError("approval entry fields are invalid")
        role, approver = row["role"], row["approver"]
        if not isinstance(role, str) or role not in ROLES or role in seen_roles:
            raise ValueError("approval roles are missing, duplicated or unexpected")
        if not isinstance(approver, str) or not approver.strip() or len(approver.strip()) > 120:
            raise ValueError("approval approver identity is missing or invalid")
        identity = approver.strip().casefold()
        if identity in seen_people:
            raise ValueError("each approval role requires a distinct approver")
        if row["decision"] != "GO":
            raise ValueError("every required role must explicitly approve GO")
        approved_at = _time(row["approved_at"], role + " approved_at")
        if approved_at < acceptance_generated:
            raise ValueError("approval timestamp predates the machine acceptance evidence")
        if approved_at > generated + timedelta(seconds=future_skew_seconds):
            raise ValueError("approval timestamp is later than the approval record")
        if approved_at > current + timedelta(seconds=future_skew_seconds):
            raise ValueError("approval timestamp is in the future")
        if (current - approved_at).total_seconds() > max_approval_age_seconds:
            raise ValueError("an approval is stale")
        seen_roles.add(role)
        seen_people.add(identity)
    if seen_roles != ROLES:
        raise ValueError("all five required approval roles must be present")

    return {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "decision": "GO",
        "ok": True,
        "candidate": {
            "engine_commit": expected_engine_commit,
            "website_commit": expected_website_commit,
        },
        "machine_acceptance": "GO",
        "human_approval_roles": sorted(seen_roles),
        "distinct_approver_count": len(seen_people),
        "approval_expires_at": expires.isoformat(),
        "scope": "point-in-time release authorization validation only; identities are not cryptographically authenticated; no deployment or broadcast action",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acceptance-report", required=True, help="absolute path to launch_day_gate.py validated output")
    parser.add_argument("--approval-record", required=True, help="absolute path to private owner-approved JSON record")
    parser.add_argument("--engine-commit", required=True, help="exact full Broadcast-Engine release commit SHA")
    parser.add_argument("--website-commit", required=True, help="exact full RF983-Radio website release commit SHA")
    parser.add_argument("--max-age-seconds", type=int, default=7200)
    parser.add_argument("--max-approval-age-seconds", type=int, default=1800)
    args = parser.parse_args()
    try:
        acceptance = _read_report(Path(args.acceptance_report))
        approval = _read_report(Path(args.approval_record))
        result = validate_authorization(
            acceptance, approval,
            expected_engine_commit=args.engine_commit,
            expected_website_commit=args.website_commit,
            max_age_seconds=args.max_age_seconds,
            max_approval_age_seconds=args.max_approval_age_seconds,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({
            "schema_version": 1, "decision": "NO_GO", "ok": False,
            "checks": [{"name": "owner_release_authorization", "ok": False,
                        "detail": "authorization validation failed (" + type(exc).__name__ + ")"}],
            "scope": "no deployment or broadcast action",
        }, indent=2), file=sys.stdout)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
