#!/usr/bin/env python3
"""Run RF983's complete local operational acceptance sequence.

This is a read-only gate: it never starts/stops services, creates backups,
restores production data, edits schedules, or sends evidence off-host.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import re
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "ops"
ENGINE = ROOT / "engine"
for directory in (OPS, ENGINE):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from backup_status import read_backup_status
from media_backup_recovery_drill import run_media_recovery_drill
from readiness_report import collect_readiness
from release_evidence_runner import run_release_checks
from backup_recovery_drill import run_recovery_drill
from runtime_rights_acceptance import audit_runtime_rights_configuration
from host_clock_sync_audit import audit_clock_sync
from watchdog_status import read_status as read_watchdog_status

STATE_NAME = re.compile(r"^rf983-backup-\d{8}T\d{12}Z\.zip$")
MEDIA_NAME = re.compile(r"^rf983-media-\d{8}T\d{12}Z\.tar$")
MAX_API_BYTES = 1024 * 1024
CLOCK_EVIDENCE_MAX_AGE_SECONDS = 30
CLOCK_EVIDENCE_MAX_FUTURE_SKEW_SECONDS = 5
CLOCK_CHECKS_BY_SOURCE = {
    "timedatectl": {"system_clock_synchronized"},
    "chrony": {"chrony_leap_status", "chrony_clock_offset"},
}


def _reject_symlink_components(path: Path, label: str) -> None:
    """Reject relative paths and symlinks in every existing path component."""
    if not path.is_absolute():
        raise ValueError(label + " path must be absolute")
    for component in (path, *path.parents):
        try:
            is_link = component.is_symlink()
        except OSError as exc:
            raise PermissionError(label + " path components could not be inspected") from exc
        if is_link:
            raise PermissionError(label + " path must not contain symbolic links")


def _private_dir(path: Path) -> None:
    _reject_symlink_components(path, "acceptance output directory")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    _reject_symlink_components(path, "acceptance output directory")
    if not path.is_dir():
        raise ValueError("acceptance output path must be a directory")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise PermissionError("acceptance output directory must be owner-only (0700)")


def _write_json(path: Path, payload: dict) -> None:
    _reject_symlink_components(path.parent, "acceptance artifact directory")
    _reject_symlink_components(path, "acceptance artifact")
    if not path.parent.is_dir():
        raise ValueError("acceptance artifact parent must be a directory")
    if path.exists() and not path.is_file():
        raise ValueError("acceptance artifact target must be a regular file")
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)


def _newest(directory: Path, pattern: re.Pattern[str]) -> Path | None:
    if directory.is_symlink() or not directory.is_dir():
        return None
    candidates = []
    with os.scandir(directory) as entries:
        for entry in entries:
            if not pattern.fullmatch(entry.name) or entry.is_symlink():
                continue
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                candidates.append((info.st_mtime_ns, entry.name, Path(entry.path)))
    return max(candidates, default=(0, "", None))[2]


def _api_get(control_url: str, token: str, path: str, timeout: int = 10) -> dict:
    parsed = urlsplit(control_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("operator acceptance API must use the local loopback HTTP control endpoint")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("operator control URL must not contain credentials, query, or fragment")
    if not token or len(token) < 32:
        raise ValueError("RF983_OPERATOR_TOKEN is missing or too short")
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout)
    prefix = parsed.path.rstrip("/")
    try:
        connection.request("GET", prefix + path, headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/json",
            "Connection": "close",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("local operator API returned HTTP " + str(response.status))
        raw = response.read(MAX_API_BYTES + 1)
        if len(raw) > MAX_API_BYTES:
            raise ValueError("operator API report exceeds the 1 MiB safety limit")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("operator API report must be a JSON object")
        return value
    finally:
        connection.close()


def _check(name: str, ok: bool, detail: str, **extra) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail, **extra}


def _backup_classes_fresh(report: dict) -> bool:
    """Require exactly one fresh state backup and one fresh media backup."""
    if not isinstance(report, dict) or report.get("state") != "healthy":
        return False
    items = report.get("items")
    if not isinstance(items, list) or len(items) != 2:
        return False
    kinds = []
    for item in items:
        if not isinstance(item, dict) or item.get("status") != "fresh":
            return False
        kind = item.get("kind")
        if not isinstance(kind, str):
            return False
        kinds.append(kind)
    return len(set(kinds)) == 2 and set(kinds) == {"engine_state", "media_library"}


def run_operational_acceptance(
    *,
    stream_url: str,
    media_root: Path,
    output_dir: Path,
    env: dict[str, str] | None = None,
    soak_seconds: int = 300,
    listeners: int = 5,
    audio_seconds: int = 30,
    readiness_fn=collect_readiness,
    backup_status_fn=read_backup_status,
    state_drill_fn=run_recovery_drill,
    media_drill_fn=run_media_recovery_drill,
    api_get_fn=_api_get,
    release_fn=run_release_checks,
    runtime_rights_fn=audit_runtime_rights_configuration,
    clock_sync_fn=audit_clock_sync,
    watchdog_status_fn=None,
) -> dict:
    """Produce one fail-closed report across host, recovery, audit and live audio."""
    environment = dict(os.environ if env is None else env)
    _private_dir(output_dir)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = output_dir / ("acceptance-" + stamp)
    _private_dir(run_dir)
    checks: list[dict] = []
    artifacts: dict[str, Path] = {}

    try:
        clock_report = clock_sync_fn()
        clock_checks = clock_report.get("checks") if isinstance(clock_report, dict) else None
        source = clock_report.get("source") if isinstance(clock_report, dict) else None
        generated_at = clock_report.get("generated_at") if isinstance(clock_report, dict) else None
        if (
            not isinstance(clock_report, dict)
            or clock_report.get("schema_version") != 1
            or not isinstance(clock_report.get("ok"), bool)
            or source not in CLOCK_CHECKS_BY_SOURCE
            or not isinstance(generated_at, str)
            or not isinstance(clock_checks, list)
            or not clock_checks
            or any(
                not isinstance(item, dict)
                or not isinstance(item.get("name"), str)
                or not item["name"]
                or not isinstance(item.get("ok"), bool)
                for item in clock_checks
            )
            or {item["name"] for item in clock_checks} != CLOCK_CHECKS_BY_SOURCE[source]
            or len({item["name"] for item in clock_checks}) != len(clock_checks)
            or clock_report["ok"] is not all(item["ok"] for item in clock_checks)
        ):
            raise ValueError("clock synchronization audit returned an invalid report")
        try:
            clock_timestamp = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("clock synchronization evidence timestamp is invalid") from exc
        if clock_timestamp.tzinfo is None or clock_timestamp.utcoffset() is None:
            raise ValueError("clock synchronization evidence timestamp must include a timezone")
        clock_age = (datetime.now(timezone.utc) - clock_timestamp.astimezone(timezone.utc)).total_seconds()
        if (
            clock_age < -CLOCK_EVIDENCE_MAX_FUTURE_SKEW_SECONDS
            or clock_age > CLOCK_EVIDENCE_MAX_AGE_SECONDS
        ):
            raise ValueError("clock synchronization evidence is stale or future-dated")
    except Exception as exc:
        clock_report = {
            "schema_version": 1, "ok": False,
            "checks": [{"name": "system_clock_synchronized", "ok": False,
                        "detail": "clock synchronization audit failed (" + type(exc).__name__ + ")"}],
        }
    _write_json(run_dir / "host-clock-sync.json", clock_report)
    artifacts["host_clock_sync"] = run_dir / "host-clock-sync.json"
    clock_ok = (
        clock_report.get("schema_version") == 1
        and clock_report.get("ok") is True
        and clock_report.get("source") in CLOCK_CHECKS_BY_SOURCE
        and isinstance(clock_report.get("generated_at"), str)
        and isinstance(clock_report.get("checks"), list)
        and bool(clock_report["checks"])
        and all(isinstance(item, dict) and item.get("ok") is True
                for item in clock_report["checks"])
    )
    checks.append(_check(
        "host_clock_synchronization", clock_ok,
        "host clock synchronization passed" if clock_ok
        else "host clock synchronization evidence is missing, invalid or outside policy",
    ))

    try:
        state_backup_dir = Path(environment.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
        media_backup_dir = Path(environment.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
        data_dir = Path(environment.get("RF983_DATA_DIR", "/var/lib/rf983"))
        database_path = Path(environment.get(
            "RF983_AUTOMATION_DB", str(data_dir / "automation.sqlite3")
        ))
        configured_paths = {
            "data": data_dir, "media": media_root, "database": database_path,
            "state backup": state_backup_dir, "media backup": media_backup_dir,
        }
        if any(not path.is_absolute() for path in configured_paths.values()):
            raise ValueError("launch storage and backup paths must all be absolute")
        readiness_environment = dict(environment)
        readiness_environment.update({
            "RF983_DATA_DIR": str(data_dir),
            "RF983_MEDIA_ROOT": str(media_root),
            "RF983_AUTOMATION_DB": str(database_path),
            "RF983_BACKUP_DIR": str(state_backup_dir),
            "RF983_MEDIA_BACKUP_DIR": str(media_backup_dir),
        })
        readiness = readiness_fn(
            env_file=environment.get("RF983_ENV_FILE", "/etc/rf983/rf983.env"),
            require_running=True,
            process_env=readiness_environment,
            icecast_config=environment.get("RF983_ICECAST_CONFIG", "/etc/icecast2/icecast.xml"),
            audit_storage=True,
            storage_paths={
                "data": data_dir,
                "media": media_root,
                "database": database_path,
                "backups": state_backup_dir,
                "media_backups": media_backup_dir,
            },
            audit_disaster_recovery_enabled=True,
            state_backup_directory=state_backup_dir,
            backup_directory=media_backup_dir,
            require_separate_backup_filesystems=True,
        )
        _write_json(run_dir / "readiness.json", readiness)
        artifacts["readiness"] = run_dir / "readiness.json"
        sections = readiness.get("sections") if isinstance(readiness, dict) else None
        storage = sections.get("persistent_storage") if isinstance(sections, dict) else None
        recovery = sections.get("disaster_recovery") if isinstance(sections, dict) else None
        storage_ok = isinstance(storage, dict) and storage.get("ready") is True
        recovery_ok = isinstance(recovery, dict) and recovery.get("ready") is True
        readiness_ok = (
            isinstance(readiness, dict)
            and readiness.get("ready") is True
            and storage_ok
            and recovery_ok
        )
        checks.append(_check(
            "host_runtime_readiness", readiness_ok,
            "host/runtime, storage headroom and independent backup-filesystem checks passed"
            if readiness_ok else
            "host/runtime readiness, storage evidence or independent backup-filesystem recovery evidence is missing or blocked",
        ))
    except Exception as exc:
        checks.append(_check("host_runtime_readiness", False,
                             "readiness evaluation failed (" + type(exc).__name__ + ")"))

    try:
        rights_runtime = runtime_rights_fn(
            env_file=environment.get("RF983_ENV_FILE", "/etc/rf983/rf983.env"),
            unit_file=environment.get("RF983_PLAYOUT_UNIT_FILE", "/etc/systemd/system/rf983-playout.service"),
        )
        if not isinstance(rights_runtime, dict):
            raise ValueError("runtime rights acceptance returned an invalid report")
    except Exception as exc:
        rights_runtime = {
            "schema_version": 1, "ok": False,
            "summary": {"passed": 0, "failed": 1, "total": 1},
            "checks": [{"name": "runtime_rights_acceptance", "ok": False,
                        "detail": "runtime rights acceptance failed (" + type(exc).__name__ + ")"}],
        }
    _write_json(run_dir / "runtime-rights-acceptance.json", rights_runtime)
    artifacts["runtime_rights_acceptance"] = run_dir / "runtime-rights-acceptance.json"
    checks.append(_check(
        "runtime_broadcast_rights", rights_runtime.get("ok") is True,
        "playout service configuration and enabled catalogue rights passed"
        if rights_runtime.get("ok") is True else
        "runtime rights enforcement is not fully configured or catalogue clearance failed",
    ))

    state_dir = Path(environment.get("RF983_BACKUP_DIR", "/var/backups/rf983"))
    media_backup_dir = Path(environment.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    try:
        backups = backup_status_fn(state_dir=state_dir, media_dir=media_backup_dir)
        _write_json(run_dir / "backup-freshness.json", backups)
        artifacts["backup_freshness"] = run_dir / "backup-freshness.json"
        fresh = _backup_classes_fresh(backups)
        checks.append(_check("backup_freshness", fresh,
                             "both local backup classes are fresh" if fresh
                             else "one or more local backup classes are missing, stale or unavailable"))
    except Exception as exc:
        backups = {}
        checks.append(_check("backup_freshness", False,
                             "backup freshness evaluation failed (" + type(exc).__name__ + ")"))

    state_archive = _newest(state_dir, STATE_NAME)
    media_archive = _newest(media_backup_dir, MEDIA_NAME)
    state_report = {"ok": False, "checks": []}
    if state_archive is not None:
        try:
            # Exercise the real restore path, but only into a disposable
            # TemporaryDirectory managed by backup_recovery_drill.
            state_report = state_drill_fn(state_archive)
        except Exception:
            state_report = {"ok": False, "checks": []}
    _write_json(run_dir / "state-recovery-drill.json", state_report)
    artifacts["state_recovery_drill"] = run_dir / "state-recovery-drill.json"
    state_ok = state_report.get("ok") is True
    checks.append(_check("state_backup_recovery", state_ok,
                         "newest state/SQLite bundle passed isolated restore and integrity checks"
                         if state_ok else "newest state backup is missing or isolated restore failed"))

    media_report = {"ok": False, "checks": []}
    if media_archive is not None:
        try:
            media_report = media_drill_fn(media_archive)
        except Exception:
            media_report = {"ok": False, "checks": []}
    _write_json(run_dir / "media-recovery-drill.json", media_report)
    artifacts["media_recovery_drill"] = run_dir / "media-recovery-drill.json"
    media_ok = media_report.get("ok") is True
    checks.append(_check("media_backup_recovery", media_ok,
                         "newest media archive passed integrity and isolated restore rehearsal"
                         if media_ok else "newest media archive is missing or isolated recovery failed"))

    token = environment.get("RF983_OPERATOR_TOKEN", "")
    control_url = environment.get("RF983_CONTROL_URL", "http://127.0.0.1:8783")
    audit_ok = timeline_ok = False
    audit_report: dict = {}
    timeline_report: dict = {}
    try:
        audit_report = api_get_fn(control_url, token, "/api/v2/audit/verify")
        audit_ok = audit_report.get("valid") is True
    except Exception:
        audit_report = {"valid": False}
    _write_json(run_dir / "audit-integrity.json", {
        "valid": audit_ok,
        "entries": audit_report.get("entries") if audit_ok else None,
        "checked_at": audit_report.get("checked_at") if audit_ok else None,
    })
    artifacts["audit_integrity"] = run_dir / "audit-integrity.json"
    checks.append(_check("operator_audit_integrity", audit_ok,
                         "local operator audit hash chain verified" if audit_ok
                         else "operator audit API unavailable or chain verification failed"))

    try:
        timeline_report = api_get_fn(control_url, token, "/api/v2/incident-timeline?limit=1")
        sources = timeline_report.get("summary", {}).get("sources", {})
        timeline_ok = all(sources.get(key) is True for key in (
            "engine_health", "independent_monitor", "public_audio_watchdog"))
    except Exception:
        timeline_report = {}
    safe_timeline = {
        "checked_at": timeline_report.get("checked_at"),
        "source_availability": timeline_report.get("summary", {}).get("sources", {}),
    }
    _write_json(run_dir / "incident-sources.json", safe_timeline)
    artifacts["incident_sources"] = run_dir / "incident-sources.json"
    checks.append(_check("incident_source_availability", timeline_ok,
                         "engine, independent monitor and public-audio watchdog sources are available"
                         if timeline_ok else "one or more incident timeline sources are unavailable"))

    watchdog_path = Path(environment.get("RF983_WATCHDOG_STATUS_FILE", "/var/lib/rf983/watchdog-status.json"))
    try:
        raw_watchdog_age = environment.get("RF983_WATCHDOG_STATUS_MAX_AGE", "120")
        watchdog_max_age = int(raw_watchdog_age)
        if not 15 <= watchdog_max_age <= 3600:
            raise ValueError("watchdog freshness policy is outside the permitted range")
        watchdog_reader = watchdog_status_fn or read_watchdog_status
        watchdog = watchdog_reader(path=watchdog_path)
        probe = watchdog.get("last_probe") if isinstance(watchdog, dict) else None
        watchdog_ok = (
            isinstance(watchdog, dict)
            and watchdog.get("available") is True
            and watchdog.get("stale") is False
            and watchdog.get("state") == "healthy"
            and watchdog.get("service") == "rf983-stream-watchdog"
            and type(watchdog.get("checks")) is int
            and watchdog.get("checks") >= 1
            and type(watchdog.get("age_seconds")) in (int, float)
            and math.isfinite(watchdog.get("age_seconds"))
            and 0 <= watchdog.get("age_seconds") <= watchdog_max_age
            and isinstance(probe, dict)
            and probe.get("ok") is True
            and probe.get("audio_decoded") is True
            and probe.get("silence_checked") is True
            and type(probe.get("decoded_seconds")) in (int, float)
            and math.isfinite(probe.get("decoded_seconds"))
            and 0 < probe.get("decoded_seconds") <= 120
        )
        safe_watchdog = {
            "available": watchdog.get("available") is True if isinstance(watchdog, dict) else False,
            "state": watchdog.get("state") if isinstance(watchdog, dict) and watchdog.get("state") in {"starting", "healthy", "degraded", "offline", "recovering", "stopped", "unknown"} else "unknown",
            "service": "rf983-stream-watchdog" if isinstance(watchdog, dict) and watchdog.get("service") == "rf983-stream-watchdog" else "unknown",
            "stale": watchdog.get("stale") is not False if isinstance(watchdog, dict) else True,
            "age_seconds": watchdog.get("age_seconds") if isinstance(watchdog, dict) and type(watchdog.get("age_seconds")) in (int, float) and math.isfinite(watchdog.get("age_seconds")) and watchdog.get("age_seconds") >= 0 else None,
            "completed_checks": watchdog.get("checks") if isinstance(watchdog, dict) and type(watchdog.get("checks")) is int and watchdog.get("checks") >= 0 else 0,
            "probe_ok": probe.get("ok") is True if isinstance(probe, dict) else False,
            "audio_decoded": probe.get("audio_decoded") is True if isinstance(probe, dict) else False,
            "silence_checked": probe.get("silence_checked") is True if isinstance(probe, dict) else False,
            "decoded_seconds": probe.get("decoded_seconds") if isinstance(probe, dict) and type(probe.get("decoded_seconds")) in (int, float) and math.isfinite(probe.get("decoded_seconds")) and 0 < probe.get("decoded_seconds") <= 120 else 0,
        }
    except Exception:
        watchdog_ok = False
        safe_watchdog = {
            "available": False, "state": "unknown", "service": "unknown", "stale": True,
            "age_seconds": None, "completed_checks": 0, "probe_ok": False,
            "audio_decoded": False, "silence_checked": False, "decoded_seconds": 0,
        }
    _write_json(run_dir / "public-audio-watchdog.json", safe_watchdog)
    artifacts["public_audio_watchdog"] = run_dir / "public-audio-watchdog.json"
    checks.append(_check(
        "public_audio_watchdog_health", watchdog_ok,
        "independent public listener decode watchdog is fresh, healthy and silence-checked"
        if watchdog_ok else "public listener decode watchdog is missing, stale, unhealthy or lacks decoded-audio evidence",
    ))

    prerequisites = all(item["ok"] for item in checks)
    release = {"ok": False, "skipped": True, "reason": "local readiness/recovery/audit prerequisites failed"}
    if prerequisites:
        try:
            release = release_fn(
                stream_url=stream_url, media_root=media_root,
                output_dir=run_dir / "public-stream-evidence",
                soak_seconds=soak_seconds, listeners=listeners,
                audio_seconds=audio_seconds, env=environment,
            )
        except Exception as exc:
            release = {"ok": False, "error": type(exc).__name__}
    _write_json(run_dir / "public-stream-acceptance.json", {
        "ok": release.get("ok") is True,
        "skipped": release.get("skipped") is True,
        "gate_exit_code": release.get("gate_exit_code"),
        "reason": release.get("reason"),
    })
    artifacts["public_stream_acceptance"] = run_dir / "public-stream-acceptance.json"
    checks.append(_check("public_stream_release_gate", release.get("ok") is True,
                         "independent public-stream evidence passed the production release gate"
                         if release.get("ok") is True else
                         "public-stream release evidence was skipped or returned NO-GO"))

    manifest_items = []
    for name, path in sorted(artifacts.items()):
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        manifest_items.append({"name": name, "bytes": size, "sha256": digest.hexdigest()})

    failed = sum(not item["ok"] for item in checks)
    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "decision": "GO" if failed == 0 else "NO_GO",
        "ok": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "artifacts": manifest_items,
        "evidence_directory": str(run_dir),
        "scope": (
            "point-in-time local operational acceptance; does not certify 24/7 uptime, "
            "listener capacity beyond the selected smoke test, disaster recovery outside this host, "
            "or provenance against a privileged host administrator"
        ),
    }
    _write_json(run_dir / "acceptance-report.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media-root", default=os.environ.get("RF983_MEDIA_ROOT", "/var/lib/rf983/media"))
    parser.add_argument("--output-dir", default=os.environ.get("RF983_ACCEPTANCE_DIR", "/var/lib/rf983/acceptance"))
    parser.add_argument("--soak-seconds", type=int, default=300)
    parser.add_argument("--listeners", type=int, default=5)
    parser.add_argument("--audio-seconds", type=int, default=30)
    args = parser.parse_args()
    try:
        report = run_operational_acceptance(
            stream_url=(os.environ.get("RF983_PUBLIC_STREAM_URL") or os.environ.get("STREAM_URL", "")).strip(),
            media_root=Path(args.media_root),
            output_dir=Path(args.output_dir),
            soak_seconds=args.soak_seconds,
            listeners=args.listeners,
            audio_seconds=args.audio_seconds,
        )
    except (OSError, ValueError, PermissionError) as exc:
        print("RF983 operational acceptance could not start: " + type(exc).__name__, file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
