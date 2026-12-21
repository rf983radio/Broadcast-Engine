#!/usr/bin/env python3
"""Verify runtime broadcast-rights configuration and catalogue clearance."""
from __future__ import annotations
import argparse
import os
import re
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "ops") not in sys.path:
    sys.path.insert(0, str(ROOT / "ops"))
from media_rights import audit_rights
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
    if stat.S_IMODE(metadata.st_mode) & 0o027:
        return False, "group-write or world permissions are present"
    if max_bytes is not None and metadata.st_size > max_bytes:
        return False, "file exceeds the configured safety limit"
    if not os.access(path, os.R_OK):
        return False, "file is not readable by the acceptance operator"
    return True, "file is private and readable"


def audit_runtime_rights_configuration(
    env_file: str | Path = "/etc/rf983/rf983.env",
    unit_file: str | Path = "/etc/systemd/system/rf983-playout.service",
    *,
    rights_audit_fn=audit_rights,
    environment_loader=load_environment_file,
) -> dict:
    """Check the configured playout environment and all enabled asset rights."""
    checks: list[dict] = []
    env_path, unit_path = Path(env_file), Path(unit_file)
    env_private, env_detail = _private_regular_file(env_path)
    checks.append(_check("environment_file_private", env_private, env_detail))

    unit_ok = False
    try:
        unit_meta = unit_path.lstat()
        if stat.S_ISREG(unit_meta.st_mode):
            unit_text = unit_path.read_text(encoding="utf-8")
            configured = []
            for raw in unit_text.splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or not line.startswith("EnvironmentFile="):
                    continue
                value = line.split("=", 1)[1].strip()
                if value.startswith("-"):
                    value = value[1:]
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                    value = value[1:-1]
                configured.append(value)
            unit_ok = configured.count(str(env_path)) == 1
    except (OSError, UnicodeError):
        unit_ok = False
    checks.append(_check(
        "playout_unit_environment_file", unit_ok,
        "playout unit references the configured environment file exactly once"
        if unit_ok else "playout unit does not reference the configured environment file exactly once",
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

    enabled = values.get("RF983_REQUIRE_MEDIA_RIGHTS", "").strip().lower() in _TRUTHY
    checks.append(_check(
        "runtime_rights_enforcement_enabled", enabled,
        "RF983_REQUIRE_MEDIA_RIGHTS is explicitly enabled"
        if enabled else "RF983_REQUIRE_MEDIA_RIGHTS must be explicitly set to 1/true/yes/on",
    ))

    database_value = values.get("RF983_AUTOMATION_DB", "").strip()
    registry_value = values.get("RF983_MEDIA_RIGHTS_REGISTRY", "").strip()
    territory = values.get("RF983_MEDIA_RIGHTS_TERRITORY", "").strip().upper()
    paths_configured = (
        bool(database_value) and bool(registry_value)
        and Path(database_value).is_absolute() and Path(registry_value).is_absolute()
        and bool(re.fullmatch(r"[A-Z]{2}", territory))
    )
    checks.append(_check(
        "rights_inputs_configured", paths_configured,
        "absolute database and registry paths plus a two-letter territory are configured"
        if paths_configured else "database, registry and two-letter territory settings are required",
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
        },
        "scope": (
            "checks the configured playout EnvironmentFile, unit-fragment reference and current "
            "rights metadata; it does not inspect systemd drop-in overrides, authenticate licence "
            "documents, or prove that live playout remains healthy"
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
