#!/usr/bin/env python3
"""Fail-closed readiness checks for the RF983 single-source playout service."""
from __future__ import annotations
import json, os, shutil, sqlite3, subprocess
from pathlib import Path
from urllib.parse import urlsplit

AUDIO_EXTENSIONS = {".mp3", ".ogg", ".opus", ".flac", ".wav", ".m4a", ".aac"}

def _result(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}

def _valid_source_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return bool(parsed.scheme == "icecast" and parsed.hostname and parsed.port
                    and parsed.username and parsed.password and parsed.path.startswith("/")
                    and not parsed.query and not parsed.fragment)
    except ValueError:
        return False

def run_preflight(env: dict[str, str] | None = None, *, which=shutil.which,
                  run=subprocess.run) -> dict:
    env = dict(os.environ if env is None else env)
    checks = []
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
