#!/usr/bin/env python3
"""Combine RF983 local deployment checks into one redacted readiness report.

This command is read-only: it does not start services, edit configuration,
open ports, or contact external services.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable, Mapping

from deployment_preflight import validate_environment
from self_hosted_preflight import run_preflight
from systemd_audit import audit_units
from runtime_service_audit import audit_runtime_services
from effective_systemd_audit import audit_effective_units
from icecast_config_audit import audit_icecast_config
from storage_layout_audit import audit_storage_layout
from backup_policy_audit import audit_backup_policy
from stream_capacity_audit import audit_stream_capacity
from cloud_runtime_audit import audit_cloud_runtime
from catalogue_intelligence import audit_catalogue
from cloud_egress_readiness import build_cloud_egress_readiness_report, read_sample_state
from unified_disaster_recovery_audit import audit_disaster_recovery

_ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")


def load_environment_file(path: str | Path) -> tuple[dict[str, str], list[dict]]:
    """Read simple KEY=value entries without shell evaluation or secret output."""
    file_path = Path(path)
    values: dict[str, str] = {}
    checks: list[dict] = []
    try:
        metadata = file_path.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError("not a regular file")
        mode_ok = not (stat.S_IMODE(metadata.st_mode) & 0o027)
        checks.append({
            "name": "environment_file_permissions",
            "ok": mode_ok,
            "detail": "environment file has no group-write or world permissions"
            if mode_ok else "environment file must not be group-writable or world-accessible",
        })
        content = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return {}, [{
            "name": "environment_file_readable",
            "ok": False,
            "detail": f"environment file is missing or unreadable ({type(exc).__name__})",
        }]

    for number, raw in enumerate(content.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            checks.append({"name": f"environment_line_{number}", "ok": False,
                           "detail": "line must use KEY=value format"})
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not _ENV_KEY.fullmatch(key):
            checks.append({"name": f"environment_line_{number}", "ok": False,
                           "detail": "environment variable name is invalid"})
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    checks.append({"name": "environment_file_readable", "ok": True,
                   "detail": "environment file parsed without shell evaluation"})
    return values, checks



def audit_cloud_egress(*, interface: str, state_file: str | Path,
                       usable_uplink_kbps: float,
                       sys_class_net: str | Path = "/sys/class/net",
                       stream_bitrate_kbps: int = 128,
                       target_listeners: int = 25,
                       protocol_overhead_percent: float = 5.0,
                       reserve_percent: float = 20.0,
                       max_sample_interval_seconds: int = 900) -> dict:
    """Combine fresh local TX-counter evidence with measured-uplink capacity."""
    try:
        previous = read_sample_state(state_file, interface)
        counter_path = Path(sys_class_net) / interface / "statistics" / "tx_bytes"
        counter = int(counter_path.read_text(encoding="ascii").strip())
        report = build_cloud_egress_readiness_report(
            interface=interface, tx_bytes=counter, sampled_at=time.time(),
            previous_state=previous, usable_uplink_kbps=usable_uplink_kbps,
            stream_bitrate_kbps=stream_bitrate_kbps,
            target_listeners=target_listeners,
            protocol_overhead_percent=protocol_overhead_percent,
            reserve_percent=reserve_percent,
            max_sample_interval_seconds=max_sample_interval_seconds,
        )
        return {
            "ready": report["ready"],
            "checks": report["checks"],
            "interface_egress": report["interface_egress"],
            "listener_capacity": report["listener_capacity"],
            "scope": report["scope"],
        }
    except (OSError, ValueError) as exc:
        return {
            "ready": False,
            "checks": [{
                "name": "cloud_egress_evidence",
                "ok": False,
                "detail": "local egress evidence unavailable or invalid (" + type(exc).__name__ + ")",
            }],
            "scope": "read-only local interface evidence; no external network requests",
        }


def collect_readiness(
    *,
    env_file: str | Path = "/etc/rf983/rf983.env",
    unit_dir: str | Path = "/etc/systemd/system",
    process_env: Mapping[str, str] | None = None,
    host_check: Callable = run_preflight,
    deployment_check: Callable = validate_environment,
    units_check: Callable = audit_units,
    require_running: bool = False,
    runtime_check: Callable = audit_runtime_services,
    runtime_security_check: Callable = audit_effective_units,
    icecast_check: Callable = audit_icecast_config,
    icecast_config: str | Path = "/etc/icecast2/icecast.xml",
    audit_storage: bool = False,
    audit_backups: bool = False,
    storage_check: Callable = audit_storage_layout,
    backup_check: Callable = audit_backup_policy,
    storage_paths: Mapping[str, str | Path] | None = None,
    storage_min_free_bytes: int = 1024**3,
    backup_directory: str | Path = "/var/backups/rf983/media",
    backup_minimum_archives: int = 1,
    backup_maximum_age_days: int = 7,
    backup_target_retention: int = 4,
    audit_stream_capacity_enabled: bool = False,
    stream_bitrate_kbps: int = 128,
    stream_target_listeners: int = 25,
    stream_usable_uplink_kbps: float | None = None,
    stream_protocol_overhead_percent: float = 5.0,
    stream_reserve_percent: float = 20.0,
    stream_capacity_check: Callable = audit_stream_capacity,
    audit_cloud_runtime_enabled: bool = False,
    cloud_snapshot_file: str | Path = "/var/lib/rf983/cloud-host-snapshot.json",
    cloud_egress_state_file: str | Path = "/var/lib/rf983/network-egress-state.json",
    cloud_network_interface: str | None = None,
    cloud_snapshot_max_age_seconds: int = 1800,
    cloud_egress_max_age_seconds: int = 1800,
    cloud_max_memory_percent: float = 90.0,
    cloud_max_disk_percent: float = 85.0,
    cloud_runtime_check: Callable = audit_cloud_runtime,
    audit_catalogue_enabled: bool = False,
    catalogue_check: Callable = audit_catalogue,
    catalogue_timeout: int = 30,
    catalogue_max_files: int = 10000,
    audit_cloud_egress_enabled: bool = False,
    cloud_egress_interface: str | None = None,
    cloud_egress_usable_uplink_kbps: float | None = None,
    cloud_egress_sys_class_net: str | Path = "/sys/class/net",
    cloud_egress_max_sample_interval_seconds: int = 900,
    cloud_egress_check: Callable = audit_cloud_egress,
    audit_disaster_recovery_enabled: bool = False,
    state_backup_directory: str | Path = "/var/backups/rf983/state",
    recovery_state_max_age_hours: float = 36,
    recovery_media_max_age_hours: float = 192,
    recovery_state_minimum_archives: int = 1,
    recovery_media_minimum_archives: int = 1,
    recovery_state_target_retention: int = 14,
    recovery_media_target_retention: int = 4,
    require_separate_backup_filesystems: bool = False,
    disaster_recovery_check: Callable = audit_disaster_recovery,
) -> dict:
    file_env, file_checks = load_environment_file(env_file)
    merged_env = dict(file_env)
    merged_env.update(dict(os.environ if process_env is None else process_env))

    deployment_problems = deployment_check(merged_env, check_filesystem=True)
    deployment_checks = [
        {"name": f"deployment_{index + 1}", "ok": False, "detail": problem}
        for index, problem in enumerate(deployment_problems)
    ]
    if not deployment_checks:
        deployment_checks = [{"name": "deployment_environment", "ok": True,
                              "detail": "control environment and filesystem checks passed"}]

    host_report = host_check(merged_env)
    unit_report = units_check(unit_dir)
    icecast_report = icecast_check(
        icecast_config,
        source_url=merged_env.get("RF983_ICECAST_SOURCE_URL"),
    )
    sections = {
        "environment_file": {"ready": all(x["ok"] for x in file_checks), "checks": file_checks},
        "deployment_environment": {"ready": not deployment_problems, "checks": deployment_checks},
        "host_preflight": host_report,
        "systemd_units": unit_report,
        "icecast_configuration": icecast_report,
    }
    if require_running:
        sections["runtime_services"] = runtime_check()
        sections["effective_systemd_security"] = runtime_security_check()
    if audit_storage:
        storage_report = storage_check(
            storage_paths, min_free_bytes=storage_min_free_bytes
        )
        sections["persistent_storage"] = storage_report
    if audit_backups:
        backup_report = backup_check(
            Path(backup_directory),
            minimum_archives=backup_minimum_archives,
            maximum_age_days=backup_maximum_age_days,
            target_retention=backup_target_retention,
        )
        sections["media_backup_policy"] = backup_report
    if audit_stream_capacity_enabled:
        capacity_report = stream_capacity_check(
            stream_bitrate_kbps=stream_bitrate_kbps,
            target_listeners=stream_target_listeners,
            usable_uplink_kbps=stream_usable_uplink_kbps,
            protocol_overhead_percent=stream_protocol_overhead_percent,
            reserve_percent=stream_reserve_percent,
        )
        sections["stream_capacity"] = capacity_report
    if audit_cloud_runtime_enabled:
        selected_interface = cloud_network_interface or merged_env.get("RF983_NETWORK_INTERFACE")
        if not selected_interface:
            sections["cloud_runtime"] = {
                "ready": False,
                "checks": [{"name": "cloud_network_interface", "ok": False,
                            "detail": "set RF983_NETWORK_INTERFACE or pass --cloud-network-interface"}],
            }
        else:
            try:
                sections["cloud_runtime"] = cloud_runtime_check(
                    snapshot_file=cloud_snapshot_file,
                    egress_state_file=cloud_egress_state_file,
                    interface=selected_interface,
                    max_snapshot_age_seconds=cloud_snapshot_max_age_seconds,
                    max_egress_age_seconds=cloud_egress_max_age_seconds,
                    max_memory_percent=cloud_max_memory_percent,
                    max_disk_percent=cloud_max_disk_percent,
                )
            except ValueError as exc:
                sections["cloud_runtime"] = {
                    "ready": False,
                    "checks": [{"name": "cloud_runtime_configuration", "ok": False,
                                "detail": f"configuration is invalid ({exc})"}],
                }
    if audit_cloud_egress_enabled:
        if not cloud_egress_interface or cloud_egress_usable_uplink_kbps is None:
            cloud_report = {
                "ready": False,
                "checks": [{
                    "name": "cloud_egress_configuration",
                    "ok": False,
                    "detail": "interface and measured usable uplink are required",
                }],
            }
        else:
            cloud_report = cloud_egress_check(
                interface=cloud_egress_interface,
                state_file=cloud_egress_state_file,
                usable_uplink_kbps=cloud_egress_usable_uplink_kbps,
                sys_class_net=cloud_egress_sys_class_net,
                stream_bitrate_kbps=stream_bitrate_kbps,
                target_listeners=stream_target_listeners,
                protocol_overhead_percent=stream_protocol_overhead_percent,
                reserve_percent=stream_reserve_percent,
                max_sample_interval_seconds=cloud_egress_max_sample_interval_seconds,
            )
        sections["cloud_egress"] = cloud_report
    if audit_disaster_recovery_enabled:
        data_directory = Path(merged_env.get("RF983_DATA_DIR", "/var/lib/rf983"))
        media_root = Path(merged_env.get("RF983_MEDIA_ROOT", "/var/lib/rf983/media"))
        try:
            recovery_report = disaster_recovery_check(
                state_backup_directory, backup_directory,
                state_max_age_hours=recovery_state_max_age_hours,
                media_max_age_hours=recovery_media_max_age_hours,
                state_minimum_archives=recovery_state_minimum_archives,
                media_minimum_archives=recovery_media_minimum_archives,
                state_target_retention=recovery_state_target_retention,
                media_target_retention=recovery_media_target_retention,
                data_directory=data_directory, media_root=media_root,
                require_separate_filesystems=require_separate_backup_filesystems,
            )
            sections["disaster_recovery"] = {
                "ready": recovery_report.get("ready") is True,
                "checks": recovery_report.get("state", {}).get("checks", [])
                    + recovery_report.get("media", {}).get("checks", [])
                    + recovery_report.get("filesystem_separation", []),
                "summary": recovery_report.get("summary", {}),
                "decision": recovery_report.get("decision", "NO_GO"),
                "scope": recovery_report.get("scope", ""),
            }
        except (OSError, ValueError, sqlite3.Error) as exc:
            sections["disaster_recovery"] = {
                "ready": False,
                "checks": [{"name": "disaster_recovery_audit_execution", "ok": False,
                    "detail": "state/media recovery audit could not complete (" + type(exc).__name__ + ")"}],
            }
    if audit_catalogue_enabled:
        database = Path(merged_env.get("RF983_AUTOMATION_DB", "/var/lib/rf983/automation.sqlite3"))
        media_root = Path(merged_env.get("RF983_MEDIA_ROOT", "/var/lib/rf983/media"))
        try:
            catalogue_report = catalogue_check(
                database, media_root, timeout=catalogue_timeout,
                max_files=catalogue_max_files,
            )
            summary = catalogue_report.get("summary", {})
            catalogue_checks = [{
                "name": "catalogue_media_integrity",
                "ok": catalogue_report.get("ok") is True,
                "detail": (
                    f"{summary.get('decoded', 0)}/{summary.get('media_files', 0)} media files decoded; "
                    f"{summary.get('errors', 0)} error(s), {summary.get('warnings', 0)} warning(s)"
                ),
            }]
            for finding in catalogue_report.get("findings", []):
                catalogue_checks.append({
                    "name": "catalogue_" + str(finding.get("code", "finding"))[:80],
                    "ok": finding.get("severity") != "error",
                    "warning": finding.get("severity") == "warning",
                    "detail": str(finding.get("detail", "catalogue finding"))[:240],
                })
            sections["media_catalogue"] = {
                "ready": catalogue_report.get("ok") is True,
                "checks": catalogue_checks,
                "summary": summary,
                "limitations": catalogue_report.get("limitations", []),
            }
        except (OSError, ValueError, sqlite3.Error) as exc:
            sections["media_catalogue"] = {
                "ready": False,
                "checks": [{
                    "name": "catalogue_audit_execution",
                    "ok": False,
                    "detail": "media catalogue audit could not complete (" + type(exc).__name__ + ")",
                }],
            }
    failed = sum(
        1 for section in sections.values()
        for item in section.get("checks", [])
        if not item.get("ok", False) and not item.get("warning", False)
    )
    warnings = sum(
        1 for section in sections.values()
        for item in section.get("checks", [])
        if item.get("warning", False)
    )
    return {
        "schema_version": 6,
        "ready": failed == 0 and all(section.get("ready", False) for section in sections.values()),
        "passed": sum(1 for section in sections.values()
                      for item in section.get("checks", []) if item.get("ok", False)),
        "failed": failed,
        "warnings": warnings,
        "sections": sections,
        "scope": (
            "read-only local readiness report; optional runtime mode checks systemd "
             "active/enabled state and effective loaded systemd security properties but never changes services, configures DNS/TLS/firewall, "
            "decodes public listener audio, or certifies uptime"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default="/etc/rf983/rf983.env")
    parser.add_argument("--unit-dir", default="/etc/systemd/system")
    parser.add_argument("--icecast-config", default="/etc/icecast2/icecast.xml")
    parser.add_argument("--audit-storage", action="store_true",
                        help="include persistent data/media/database/backup capacity checks")
    parser.add_argument("--storage-min-free-bytes", type=int, default=1024**3)
    parser.add_argument("--audit-backups", action="store_true",
                        help="include local media archive integrity and freshness checks")
    parser.add_argument("--backup-directory", default="/var/backups/rf983/media")
    parser.add_argument("--backup-minimum-archives", type=int, default=1)
    parser.add_argument("--backup-maximum-age-days", type=int, default=7)
    parser.add_argument("--backup-target-retention", type=int, default=4)
    parser.add_argument("--audit-disaster-recovery", action="store_true", help="verify state and media backup archives, freshness, retention and filesystem separation")
    parser.add_argument("--state-backup-directory", default="/var/backups/rf983/state")
    parser.add_argument("--recovery-state-max-age-hours", type=float, default=36)
    parser.add_argument("--recovery-media-max-age-hours", type=float, default=192)
    parser.add_argument("--recovery-state-minimum-archives", type=int, default=1)
    parser.add_argument("--recovery-media-minimum-archives", type=int, default=1)
    parser.add_argument("--recovery-state-target-retention", type=int, default=14)
    parser.add_argument("--recovery-media-target-retention", type=int, default=4)
    parser.add_argument("--require-separate-backup-filesystems", action="store_true", help="make same-filesystem backup placement a hard failure")
    parser.add_argument("--audit-catalogue", action="store_true", help="fully decode and reconcile catalogue media, news, playlists and on-disk files")
    parser.add_argument("--catalogue-timeout", type=int, default=30, help="per-file media audit timeout in seconds (1–180)")
    parser.add_argument("--catalogue-max-files", type=int, default=10000, help="maximum audio files inspected (1–100000)")
    parser.add_argument("--audit-stream-capacity", action="store_true", help="include listener egress planning using measured usable uplink")
    parser.add_argument("--audit-cloud-egress", action="store_true",
                        help="require fresh local egress evidence and measured-uplink listener capacity")
    parser.add_argument("--cloud-egress-interface", help="actual outbound Linux interface name")
    parser.add_argument("--cloud-egress-state-file", default="/var/lib/rf983/network-egress-state.json")
    parser.add_argument("--cloud-egress-usable-uplink-kbps", type=float,
                        help="operator-measured sustained usable outbound capacity")
    parser.add_argument("--cloud-egress-sys-class-net", default="/sys/class/net", help=argparse.SUPPRESS)
    parser.add_argument("--cloud-egress-max-sample-interval-seconds", type=int, default=900)
    parser.add_argument("--stream-bitrate-kbps", type=int, default=128)
    parser.add_argument("--stream-target-listeners", type=int, default=25)
    parser.add_argument("--stream-usable-uplink-kbps", type=float, help="measured sustained usable outbound capacity")
    parser.add_argument("--stream-protocol-overhead-percent", type=float, default=5.0)
    parser.add_argument("--stream-reserve-percent", type=float, default=20.0)
    parser.add_argument("--audit-cloud-runtime", action="store_true",
                        help="require fresh host snapshot, egress state, resource headroom and active core services")
    parser.add_argument("--cloud-snapshot-file", default="/var/lib/rf983/cloud-host-snapshot.json")
    parser.add_argument("--cloud-network-interface", help="verified outbound interface; defaults to RF983_NETWORK_INTERFACE")
    parser.add_argument("--cloud-snapshot-max-age-seconds", type=int, default=1800)
    parser.add_argument("--cloud-egress-max-age-seconds", type=int, default=1800)
    parser.add_argument("--cloud-max-memory-percent", type=float, default=90.0)
    parser.add_argument("--cloud-max-disk-percent", type=float, default=85.0)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--require-running", action="store_true",
        help="also audit active/enabled runtime services and effective systemd security properties",
    )
    args = parser.parse_args()
    if not 1 <= args.catalogue_timeout <= 180 or not 1 <= args.catalogue_max_files <= 100000:
        parser.error("catalogue-timeout must be 1–180 and catalogue-max-files must be 1–100000")
    if args.audit_disaster_recovery and (
        not 0.1 <= args.recovery_state_max_age_hours <= 720
        or not 0.1 <= args.recovery_media_max_age_hours <= 720
        or args.recovery_state_minimum_archives < 0
        or args.recovery_media_minimum_archives < 0
        or args.recovery_state_target_retention < max(1, args.recovery_state_minimum_archives)
        or args.recovery_media_target_retention < max(1, args.recovery_media_minimum_archives)
    ):
        parser.error("disaster-recovery age windows must be 0.1–720 hours and retention targets must meet minimum archive counts")
    if args.audit_cloud_egress and (
        not args.cloud_egress_interface or args.cloud_egress_usable_uplink_kbps is None
    ):
        parser.error("--audit-cloud-egress requires --cloud-egress-interface and --cloud-egress-usable-uplink-kbps")
    if args.cloud_egress_max_sample_interval_seconds <= 0:
        parser.error("--cloud-egress-max-sample-interval-seconds must be positive")
    report = collect_readiness(
        env_file=args.env_file, unit_dir=args.unit_dir,
        require_running=args.require_running, icecast_config=args.icecast_config,
        audit_storage=args.audit_storage, audit_backups=args.audit_backups,
        audit_disaster_recovery_enabled=args.audit_disaster_recovery,
        state_backup_directory=args.state_backup_directory,
        recovery_state_max_age_hours=args.recovery_state_max_age_hours,
        recovery_media_max_age_hours=args.recovery_media_max_age_hours,
        recovery_state_minimum_archives=args.recovery_state_minimum_archives,
        recovery_media_minimum_archives=args.recovery_media_minimum_archives,
        recovery_state_target_retention=args.recovery_state_target_retention,
        recovery_media_target_retention=args.recovery_media_target_retention,
        require_separate_backup_filesystems=args.require_separate_backup_filesystems,
        storage_min_free_bytes=args.storage_min_free_bytes,
        backup_directory=args.backup_directory,
        backup_minimum_archives=args.backup_minimum_archives,
        backup_maximum_age_days=args.backup_maximum_age_days,
        backup_target_retention=args.backup_target_retention,
        audit_stream_capacity_enabled=args.audit_stream_capacity,
        stream_bitrate_kbps=args.stream_bitrate_kbps,
        stream_target_listeners=args.stream_target_listeners,
        stream_usable_uplink_kbps=args.stream_usable_uplink_kbps,
        stream_protocol_overhead_percent=args.stream_protocol_overhead_percent,
        stream_reserve_percent=args.stream_reserve_percent,
        audit_cloud_runtime_enabled=args.audit_cloud_runtime,
        cloud_snapshot_file=args.cloud_snapshot_file,
        cloud_network_interface=args.cloud_network_interface,
        cloud_snapshot_max_age_seconds=args.cloud_snapshot_max_age_seconds,
        cloud_egress_max_age_seconds=args.cloud_egress_max_age_seconds,
        cloud_max_memory_percent=args.cloud_max_memory_percent,
        cloud_max_disk_percent=args.cloud_max_disk_percent,
        audit_catalogue_enabled=args.audit_catalogue,
        catalogue_timeout=args.catalogue_timeout,
        catalogue_max_files=args.catalogue_max_files,
        audit_cloud_egress_enabled=args.audit_cloud_egress,
        cloud_egress_interface=args.cloud_egress_interface,
        cloud_egress_usable_uplink_kbps=args.cloud_egress_usable_uplink_kbps,
        cloud_egress_sys_class_net=args.cloud_egress_sys_class_net,
        cloud_egress_max_sample_interval_seconds=args.cloud_egress_max_sample_interval_seconds,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for section_name, section in report["sections"].items():
            print(f"\n[{section_name}] {'READY' if section['ready'] else 'BLOCKED'}")
            for item in section["checks"]:
                status = 'WARN' if item.get('warning') else ('PASS' if item['ok'] else 'FAIL')
                print(f"  [{status}] {item['name']}: {item['detail']}")
        print(f"\nSummary: {report['passed']} passed, {report['failed']} failed, {report['warnings']} warning(s)")
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
