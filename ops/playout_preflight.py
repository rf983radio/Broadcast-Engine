#!/usr/bin/env python3
"""Fail-closed readiness checks for the RF983 single-source playout service."""
from __future__ import annotations
import json, os, re, shutil, sqlite3, stat, subprocess, sys
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit
from deployment_preflight import _valid_private_service_host

ENGINE = Path(__file__).resolve().parents[1] / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

AUDIO_EXTENSIONS = {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aac"}

def _result(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}

def _valid_source_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return bool(parsed.scheme == "icecast" and parsed.hostname
                    and _valid_private_service_host(parsed.hostname) and parsed.port
                    and parsed.username and parsed.password and parsed.path.startswith("/")
                    and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


def _rights_preflight(env: dict[str, str], database: Path) -> list[dict]:
    """Require explicit production rights enforcement and a complete current registry."""
    truthy = {"1", "true", "yes", "on"}
    enabled = env.get("RF983_REQUIRE_MEDIA_RIGHTS", "").strip().lower() in truthy
    checks = [_result(
        "media_rights_enforcement_enabled", enabled,
        "Runtime media-rights enforcement is explicitly enabled"
        if enabled else "RF983_REQUIRE_MEDIA_RIGHTS must be explicitly enabled before playout",
    )]
    registry_value = env.get("RF983_MEDIA_RIGHTS_REGISTRY", "").strip()
    territory = env.get("RF983_MEDIA_RIGHTS_TERRITORY", "IN").strip().upper()
    configured = bool(registry_value) and Path(registry_value).is_absolute()
    territory_ok = bool(re.fullmatch(r"[A-Z]{2}", territory))
    checks.append(_result(
        "media_rights_inputs", configured and territory_ok,
        "Absolute rights-registry path and two-letter territory are configured"
        if configured and territory_ok else
        "RF983_MEDIA_RIGHTS_REGISTRY must be absolute and territory must be a two-letter country code",
    ))
    registry = Path(registry_value) if configured else None
    registry_ok = False
    if registry is not None:
        try:
            metadata = registry.lstat()
            mode = stat.S_IMODE(metadata.st_mode)
            registry_ok = (
                stat.S_ISREG(metadata.st_mode)
                and not (mode & 0o027)
                and metadata.st_size <= 8 * 1024 * 1024
                and os.access(registry, os.R_OK)
            )
        except OSError:
            registry_ok = False
    checks.append(_result(
        "media_rights_registry_private", registry_ok,
        "Rights registry is a readable bounded regular file with no group-write or world permissions"
        if registry_ok else
        "Rights registry is missing, unreadable, unsafe, oversized or not a regular file",
    ))
    clearance = False
    if enabled and configured and registry_ok and territory_ok:
        try:
            from media_rights import audit_rights
            report = audit_rights(database, registry, territory=territory)
            summary = report.get("summary") if isinstance(report, dict) else None
            findings = report.get("findings") if isinstance(report, dict) else None
            count = summary.get("enabled_assets") if isinstance(summary, dict) else None
            covered = summary.get("assets_with_rights_records") if isinstance(summary, dict) else None
            errors = summary.get("errors") if isinstance(summary, dict) else None
            clearance = (
                report.get("schema_version") == 1
                and report.get("territory") == territory
                and report.get("ok") is True
                and isinstance(findings, list)
                and isinstance(count, int) and not isinstance(count, bool) and count > 0
                and isinstance(covered, int) and not isinstance(covered, bool) and covered == count
                and isinstance(errors, int) and not isinstance(errors, bool) and errors == 0
                and all(isinstance(item, dict) and item.get("severity") != "error"
                        for item in findings)
            )
        except Exception:
            clearance = False
    checks.append(_result(
        "broadcast_rights_clearance", clearance,
        "Every enabled catalogue asset has current broadcast permission for the configured territory"
        if clearance else
        "Rights audit failed, was unavailable, or did not clear every enabled asset",
    ))
    return checks

def _content_governance_preflight(env: dict[str, str], database: Path,
                                   media_root: Path) -> list[dict]:
    """Require Part 5 approval for every enabled music/news catalogue item."""
    truthy = {"1", "true", "yes", "on"}
    enabled = env.get("RF983_REQUIRE_CONTENT_GOVERNANCE", "").strip().lower() in truthy
    checks = [_result(
        "content_governance_enforcement_enabled", enabled,
        "Runtime Part 5 content-governance enforcement is explicitly enabled"
        if enabled else
        "RF983_REQUIRE_CONTENT_GOVERNANCE must be explicitly enabled before playout",
    )]
    territory = env.get("RF983_MEDIA_RIGHTS_TERRITORY", "IN").strip().upper()
    territory_ok = bool(re.fullmatch(r"[A-Z]{2}", territory))
    checks.append(_result(
        "content_governance_inputs", territory_ok and database.is_file() and media_root.is_dir(),
        "Automation database, media root and two-letter territory are available"
        if territory_ok and database.is_file() and media_root.is_dir()
        else "Content governance requires the configured automation database, media root and two-letter territory",
    ))
    clearance = False
    if enabled and territory_ok and database.is_file() and media_root.is_dir():
        try:
            from content_governance import ContentGovernanceStore
            report = ContentGovernanceStore(
                database, media_root, initialize_schema=False
            ).audit_catalogue(territory=territory, at=datetime.now(timezone.utc).isoformat())
            checked = report.get("checked") if isinstance(report, dict) else None
            failures = report.get("failures") if isinstance(report, dict) else None
            checked_assets = report.get("checked_assets") if isinstance(report, dict) else None
            clearance = (
                report.get("ok") is True
                and report.get("territory") == territory
                and isinstance(checked, int) and not isinstance(checked, bool) and checked > 0
                and failures == []
                and isinstance(checked_assets, list) and len(checked_assets) == checked
            )
        except Exception:
            clearance = False
    checks.append(_result(
        "content_governance_clearance", clearance,
        "Every enabled music and Malayalam news item has current Part 5 approval"
        if clearance else
        "Part 5 content audit failed, was unavailable, or did not clear every enabled catalogue item",
    ))
    return checks


def run_preflight(env: dict[str, str] | None = None, *, which=shutil.which,
                  run=subprocess.run) -> dict:
    env = dict(os.environ if env is None else env)
    approved = env.get("RF983_PRODUCTION_APPROVED", "").strip().lower() in {"1", "true", "yes", "on"}
    checks = [_result(
        "production_approval", approved,
        "Production broadcast has explicit operator approval"
        if approved else "RF983_PRODUCTION_APPROVED must be explicitly set to 1 before playout",
    )]
    source = env.get("RF983_ICECAST_SOURCE_URL", "")
    playlist_id = env.get("RF983_DEFAULT_PLAYLIST_ID", "")
    db_value = env.get("RF983_AUTOMATION_DB", "")
    media_value = env.get("RF983_MEDIA_ROOT", "")
    database = Path(db_value) if db_value else Path("/__rf983_missing_database__")
    media_root = Path(media_value) if media_value else Path("/__rf983_missing_media__")
    data_dir = Path(env.get("RF983_DATA_DIR", "engine/data"))
    status_value = env.get("RF983_PLAYOUT_STATUS_FILE") or env.get("RF983_LIVE_STATUS_FILE") or str(data_dir / "playout-status.json")
    status_file = Path(status_value)

    source_ok = _valid_source_url(source)
    checks.append(_result("source_configuration", source_ok,
        "Icecast source URL configured (credentials hidden)" if source_ok else
        "RF983_ICECAST_SOURCE_URL must be a credentialed icecast:// URL with host, port and mount"))
    playlist_configured = bool(playlist_id.strip())
    checks.append(_result("playlist_configuration", playlist_configured,
        "Default playlist ID configured" if playlist_configured else "RF983_DEFAULT_PLAYLIST_ID is missing"))

    ffmpeg = which("ffmpeg")
    checks.append(_result("ffmpeg_binary", bool(ffmpeg),
        "FFmpeg executable found" if ffmpeg else "ffmpeg was not found on PATH"))
    if ffmpeg:
        try:
            result = run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
                         text=True, timeout=10, check=False)
            encoder_ok = result.returncode == 0 and "libmp3lame" in ((result.stdout or "") + (result.stderr or ""))
        except (OSError, subprocess.SubprocessError):
            encoder_ok = False
        checks.append(_result("mp3_encoder", encoder_ok,
            "FFmpeg libmp3lame encoder available" if encoder_ok else
            "FFmpeg could not confirm the libmp3lame encoder"))

    try:
        db_ok = bool(db_value) and database.is_file() and database.stat().st_size > 0
    except OSError:
        db_ok = False
    media_ok = bool(media_value) and media_root.is_dir()
    checks.append(_result("automation_database", db_ok,
        "Automation database exists" if db_ok else "Configured automation database is missing or empty"))
    checks.append(_result("media_root", media_ok,
        "Media root directory exists" if media_ok else "Configured media root directory does not exist"))

    checks.extend(_rights_preflight(env, database))
    checks.extend(_content_governance_preflight(env, database, media_root))

    playlist_ok = False
    media_items_ok = False
    if db_ok and media_ok and playlist_configured:
        try:
            with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as db:
                rows = db.execute(
                    """SELECT t.path FROM playlist_tracks p
                       JOIN tracks t ON t.id=p.track_id
                       WHERE p.playlist_id=? AND t.enabled=1 ORDER BY p.position""",
                    (playlist_id.strip(),)).fetchall()
            playlist_ok = bool(rows)
            media_checks = []
            root = media_root.resolve()
            for (relative,) in rows:
                try:
                    candidate = (root / relative).resolve()
                    candidate.relative_to(root)
                    media_checks.append(candidate.suffix.lower() in AUDIO_EXTENSIONS
                                        and candidate.is_file() and candidate.stat().st_size > 0)
                except (TypeError, ValueError, OSError):
                    media_checks.append(False)
            media_items_ok = bool(media_checks) and all(media_checks)
        except (sqlite3.Error, OSError, ValueError):
            playlist_ok = media_items_ok = False
    checks.append(_result("playlist_ready", playlist_ok,
        "Default playlist has enabled tracks" if playlist_ok else "Default playlist is missing, empty or unreadable"))
    checks.append(_result("playlist_media", media_items_ok,
        "All enabled playlist media files exist and are non-empty" if media_items_ok else
        "One or more enabled playlist media files are missing or unsafe"))

    status_ok = status_file.parent.is_dir() and os.access(status_file.parent, os.W_OK)
    checks.append(_result("status_path", status_ok,
        "Runtime status directory is writable" if status_ok else
        "Playout status file must be inside an existing writable directory"))
    return {"ok": all(item["ok"] for item in checks), "checks": checks}

def main() -> int:
    report = run_preflight()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
