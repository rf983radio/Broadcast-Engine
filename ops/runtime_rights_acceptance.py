#!/usr/bin/env python3
"""Verify runtime broadcast-rights configuration and catalogue clearance."""
from __future__ import annotations
import argparse
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "ops") not in sys.path:
    sys.path.insert(0, str(ROOT / "ops"))
from media_rights import audit_rights
from rights_evidence_audit import audit_evidence_files
from readiness_report import load_environment_file

_TRUTHY = {"1", "true", "yes", "on"}
_MAX_REGISTRY_BYTES = 8 * 1024 * 1024


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _private_regular_file(path: Path, *, max_bytes: int | None = None) -> tuple[bool, str]:
    try:
        metadata = path.lstat()
    except OSError as exc:
        return False, type(exc).__name__
    if not stat.S_ISREG(metadata.st_mode):
        return False, "not a regular non-symlink file"
    # The documented systemd service runs as rf983 and reads root:rf983
    # files with mode 0640. Permit group-read, but never group-write or any
    # world access; lstat above rejects symlinks.
    if stat.S_IMODE(metadata.st_mode) & 0o027:
        return False, "group-write or world permissions are present"
    if max_bytes is not None and metadata.st_size > max_bytes:
        return False, "file exceeds the configured safety limit"
    if not os.access(path, os.R_OK):
        return False, "file is not readable by the acceptance operator"
    return True, "file is private and readable"

def _private_media_directory(path: Path) -> tuple[bool, str]:
    if not path.is_absolute():
        return False, "media root must be an absolute path"
    for component in (path, *path.parents):
        try:
            if component.is_symlink():
                return False, "media root path contains a symbolic link"
        except OSError as exc:
            return False, type(exc).__name__
    try:
        metadata = path.lstat()
    except OSError as exc:
        return False, type(exc).__name__
    if not stat.S_ISDIR(metadata.st_mode):
        return False, "media root is not a regular directory"
    if stat.S_IMODE(metadata.st_mode) & 0o022:
        return False, "media root is group/world-writable"
    if not os.access(path, os.R_OK | os.X_OK):
        return False, "media root is not accessible to the acceptance operator"
    return True, "media root is a non-symlink, non-writable directory"


def audit_runtime_rights_configuration(
    env_file: str | Path = "/etc/rf983/rf983.env",
    unit_file: str | Path = "/etc/systemd/system/rf983-playout.service",
    *,
    rights_audit_fn=audit_rights,
    content_governance_audit_fn=None,
    environment_loader=load_environment_file,
) -> dict:
    """Check the configured playout environment and all enabled asset rights."""
    checks: list[dict] = []
    env_path, unit_path = Path(env_file), Path(unit_file)
    env_private, env_detail = _private_regular_file(env_path)
    checks.append(_check("environment_file_private", env_private, env_detail))

    unit_text = None
    unit_read_ok = False
    try:
        if unit_path == Path("/etc/systemd/system/rf983-playout.service"):
            effective = subprocess.run(
                ["systemctl", "cat", "--no-pager", "rf983-playout.service"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, timeout=8, check=False,
            )
            if effective.returncode == 0:
                unit_text = effective.stdout
        else:
            unit_meta = unit_path.lstat()
            if stat.S_ISREG(unit_meta.st_mode):
                unit_text = unit_path.read_text(encoding="utf-8")
        unit_read_ok = isinstance(unit_text, str) and bool(unit_text)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        unit_read_ok = False

    environment_files = []
    exec_starts = []
    unset_variables = []
    if unit_read_ok:
        for raw in unit_text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", ";")) or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key == "EnvironmentFile":
                value = value.strip()
                if value.startswith("-"):
                    value = value[1:]
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                    value = value[1:-1]
                environment_files.append(value)
            elif key == "ExecStart" and value.strip():
                exec_starts.append(value.strip())
            elif key == "UnsetEnvironment":
                unset_variables.extend(value.split())

    unit_ok = unit_read_ok and environment_files == [str(env_path)]
    checks.append(_check(
        "playout_unit_environment_file", unit_ok,
        "effective playout unit references only the configured environment file"
        if unit_ok else "effective playout unit is unreadable or has missing/extra EnvironmentFile entries",
    ))

    expected_playout = "/opt/rf983/Broadcast-Engine/engine/playout.py"
    exec_ok = False
    if len(exec_starts) == 1:
        try:
            command = __import__("shlex").split(exec_starts[0])
            exec_ok = len(command) >= 2 and command[0] == "/usr/bin/python3" and command[1] == expected_playout
        except ValueError:
            exec_ok = False
    checks.append(_check(
        "playout_unit_exec", exec_ok,
        "effective ExecStart invokes the RF983 playout engine with system Python"
        if exec_ok else "effective ExecStart is missing, ambiguous, or does not invoke the RF983 playout engine",
    ))

    protected_unset = {"RF983_REQUIRE_MEDIA_RIGHTS", "RF983_REQUIRE_CONTENT_GOVERNANCE",
                       "RF983_REQUIRE_MEDIA_PROBE", "RF983_AUTOMATION_DB", "RF983_MEDIA_ROOT",
                       "RF983_MEDIA_RIGHTS_REGISTRY", "RF983_MEDIA_RIGHTS_TERRITORY",
                       "RF983_MEDIA_RIGHTS_EVIDENCE_ROOT"}
    unset_ok = not any(
        token.split("=", 1)[0] in protected_unset for value in unset_variables
        for token in re.split(r"[,;]", value)
    )
    checks.append(_check(
        "playout_unit_preserves_rights_environment", unset_ok,
        "effective unit does not unset rights enforcement or its required inputs"
        if unset_ok else "effective unit unsets a required rights enforcement variable",
    ))

    values: dict[str, str] = {}
    try:
        values, parse_checks = environment_loader(env_path)
        parsed_ok = bool(parse_checks) and all(
            isinstance(item, dict) and item.get("ok") is True for item in parse_checks
        )
    except Exception:
        parsed_ok = False
    checks.append(_check(
        "environment_file_parse", parsed_ok,
        "configured environment file parsed without shell evaluation"
        if parsed_ok else "configured environment file is missing, unsafe or malformed",
    ))

    approved = values.get("RF983_PRODUCTION_APPROVED", "").strip().lower() in _TRUTHY
    checks.append(_check(
        "production_approval", approved,
        "RF983 production broadcast has explicit operator approval"
        if approved else "RF983_PRODUCTION_APPROVED must be explicitly set to 1 before production acceptance",
    ))

    enabled = values.get("RF983_REQUIRE_MEDIA_RIGHTS", "").strip().lower() in _TRUTHY
    checks.append(_check(
        "runtime_rights_enforcement_enabled", enabled,
        "RF983_REQUIRE_MEDIA_RIGHTS is explicitly enabled"
        if enabled else "RF983_REQUIRE_MEDIA_RIGHTS must be explicitly set to 1/true/yes/on",
    ))

    governance_enabled = values.get("RF983_REQUIRE_CONTENT_GOVERNANCE", "").strip().lower() in _TRUTHY
    checks.append(_check(
        "runtime_content_governance_enabled", governance_enabled,
        "RF983_REQUIRE_CONTENT_GOVERNANCE is explicitly enabled"
        if governance_enabled else "RF983_REQUIRE_CONTENT_GOVERNANCE must be explicitly set to 1/true/yes/on",
    ))

    media_probe_enabled = values.get("RF983_REQUIRE_MEDIA_PROBE", "").strip().lower() in _TRUTHY
    checks.append(_check(
        "runtime_media_probe_enabled", media_probe_enabled,
        "RF983_REQUIRE_MEDIA_PROBE is explicitly enabled"
        if media_probe_enabled else "RF983_REQUIRE_MEDIA_PROBE must be explicitly set to 1/true/yes/on",
    ))

    database_value = values.get("RF983_AUTOMATION_DB", "").strip()
    registry_value = values.get("RF983_MEDIA_RIGHTS_REGISTRY", "").strip()
    media_root_value = values.get("RF983_MEDIA_ROOT", "").strip()
    evidence_root_value = values.get("RF983_MEDIA_RIGHTS_EVIDENCE_ROOT", "").strip()
    territory = values.get("RF983_MEDIA_RIGHTS_TERRITORY", "").strip().upper()
    paths_configured = (
        bool(database_value) and bool(registry_value) and bool(media_root_value)
        and Path(database_value).is_absolute() and Path(registry_value).is_absolute()
        and Path(media_root_value).is_absolute() and bool(evidence_root_value)
        and Path(evidence_root_value).is_absolute()
        and bool(re.fullmatch(r"[A-Z]{2}", territory))
    )
    checks.append(_check(
        "rights_inputs_configured", paths_configured,
        "absolute database, registry and media-root paths plus a two-letter territory are configured"
        if paths_configured else "database, registry, media-root, evidence-root and two-letter territory settings are required",
    ))

    if paths_configured:
        database, registry = Path(database_value), Path(registry_value)
        database_ok, database_detail = _private_regular_file(database)
        registry_ok, registry_detail = _private_regular_file(registry, max_bytes=_MAX_REGISTRY_BYTES)
    else:
        database_ok = registry_ok = False
        database_detail = registry_detail = "required configuration is unavailable"
    checks.append(_check("automation_database_private", database_ok, database_detail))
    checks.append(_check("rights_registry_private", registry_ok, registry_detail))

    evidence_root = Path(evidence_root_value) if evidence_root_value else Path("/")
    evidence_root_ok, evidence_root_detail = (
        _private_media_directory(evidence_root) if evidence_root_value
        else (False, "rights evidence root is not configured")
    )
    checks.append(_check(
        "rights_evidence_root_private", evidence_root_ok, evidence_root_detail,
    ))
    evidence_report = None
    if paths_configured and registry_ok and evidence_root_ok:
        try:
            evidence_report = audit_evidence_files(registry, evidence_root)
        except Exception:
            evidence_report = None
    evidence_summary = evidence_report.get("summary") if isinstance(evidence_report, dict) else None
    evidence_checks = evidence_report.get("checks") if isinstance(evidence_report, dict) else None
    evidence_valid = (
        isinstance(evidence_report, dict) and evidence_report.get("schema_version") == 1
        and evidence_report.get("ok") is True
        and isinstance(evidence_summary, dict)
        and isinstance(evidence_checks, list) and bool(evidence_checks)
        and all(isinstance(item, dict) and item.get("ok") is True for item in evidence_checks)
        and evidence_summary.get("total") == len(evidence_checks)
        and evidence_summary.get("failed") == 0
        and evidence_summary.get("passed") == len(evidence_checks)
    )
    checks.append(_check(
        "rights_evidence_files_integrity", evidence_valid,
        "every rights registry evidence file exists privately and matches its SHA-256 digest"
        if evidence_valid else "rights evidence files are missing, unsafe, incomplete or do not match their recorded SHA-256 digests",
    ))

    media_root = Path(media_root_value) if media_root_value else Path("/")
    media_root_ok, media_root_detail = (
        _private_media_directory(media_root) if media_root_value
        else (False, "media root is not configured")
    )
    checks.append(_check("media_root_private_and_accessible", media_root_ok, media_root_detail))

    report = None
    if paths_configured and database_ok and registry_ok and enabled and unit_ok and env_private and parsed_ok:
        try:
            report = rights_audit_fn(database, registry, territory=territory)
        except Exception:
            report = None

    summary = report.get("summary") if isinstance(report, dict) else None
    findings = report.get("findings") if isinstance(report, dict) else None
    enabled_assets = summary.get("enabled_assets") if isinstance(summary, dict) else None
    covered_assets = summary.get("assets_with_rights_records") if isinstance(summary, dict) else None
    errors = summary.get("errors") if isinstance(summary, dict) else None
    structurally_valid = (
        isinstance(report, dict)
        and report.get("schema_version") == 1
        and report.get("territory") == territory
        and report.get("ok") is True
        and isinstance(findings, list)
        and all(isinstance(item, dict) and item.get("severity") in {"error", "warning"} for item in findings)
        and isinstance(enabled_assets, int) and not isinstance(enabled_assets, bool)
        and isinstance(covered_assets, int) and not isinstance(covered_assets, bool)
        and isinstance(errors, int) and not isinstance(errors, bool)
        and enabled_assets > 0 and covered_assets == enabled_assets and errors == 0
        and all(item.get("severity") != "error" for item in findings)
    )
    checks.append(_check(
        "broadcast_rights_clearance", structurally_valid,
        "every enabled catalogue asset has current broadcast permission for the configured territory"
        if structurally_valid else "rights audit failed, was unavailable, or did not clear every enabled asset",
    ))

    governance_report = None
    if paths_configured and database_ok and media_root_ok and governance_enabled and unit_ok and env_private and parsed_ok:
        try:
            if content_governance_audit_fn is None:
                from content_governance import ContentGovernanceStore
                governance_store = ContentGovernanceStore(
                    database, media_root, initialize_schema=False,
                )
                governance_report = governance_store.audit_catalogue(territory=territory)
            else:
                governance_report = content_governance_audit_fn(database, territory=territory)
        except Exception:
            governance_report = None

    governance_checked = (
        governance_report.get("checked") if isinstance(governance_report, dict) else None
    )
    governance_failures = (
        governance_report.get("failures") if isinstance(governance_report, dict) else None
    )
    governance_valid = (
        isinstance(governance_report, dict)
        and governance_report.get("ok") is True
        and isinstance(governance_checked, int) and not isinstance(governance_checked, bool)
        and governance_checked > 0
        and isinstance(governance_failures, list) and not governance_failures
        and isinstance(governance_report.get("checked_assets"), list)
        and len(governance_report["checked_assets"]) == governance_checked
    )
    checks.append(_check(
        "content_governance_catalogue_clearance", governance_valid,
        "every enabled music/news item passed current Part 5 content, rights and editorial governance"
        if governance_valid else "content-governance audit was unavailable, incomplete, or rejected one or more enabled assets",
    ))
    failed = sum(item["ok"] is False for item in checks)
    return {
        "schema_version": 1,
        "ok": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "rights_summary": {
            "territory": territory if paths_configured else None,
            "enabled_assets": enabled_assets if isinstance(enabled_assets, int) and not isinstance(enabled_assets, bool) else None,
            "assets_with_rights_records": covered_assets if isinstance(covered_assets, int) and not isinstance(covered_assets, bool) else None,
            "errors": errors if isinstance(errors, int) and not isinstance(errors, bool) else None,
            "warnings": summary.get("warnings") if isinstance(summary, dict) else None,
        "evidence_files_verified": evidence_summary.get("passed") if isinstance(evidence_summary, dict) else None,
        },
        "scope": (
            "checks the effective systemd unit configuration, rights EnvironmentFile and current "
            "rights metadata; it does not authenticate licence documents or prove that live "
            "playout remains healthy"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default="/etc/rf983/rf983.env")
    parser.add_argument("--unit-file", default="/etc/systemd/system/rf983-playout.service")
    args = parser.parse_args()
    result = audit_runtime_rights_configuration(args.env_file, args.unit_file)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
