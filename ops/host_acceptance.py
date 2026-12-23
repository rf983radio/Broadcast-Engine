#!/usr/bin/env python3
"""Run a single RF983 host acceptance report without exposing secrets."""
from __future__ import annotations
import argparse, json, os, stat, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from playout_status import STATES
sys.path.insert(0, str(ROOT / "ops"))
from playout_preflight import run_preflight

def evaluate_runtime_status(snapshot: dict, max_age: int = 30, now: datetime | None = None) -> tuple[bool, str]:
    state = snapshot.get("state", snapshot.get("status", "unknown"))
    if state not in {"playing", "on_air"}: return False, f"playout is not actively feeding audio (state={state})"
    if snapshot.get("stale") is True: return False, "playout heartbeat is stale"
    try:
        timestamp = datetime.fromisoformat(snapshot["updated_at"])
        if timestamp.tzinfo is None: raise ValueError("timezone missing")
        age = ((now or datetime.now(timezone.utc)) - timestamp.astimezone(timezone.utc)).total_seconds()
    except (KeyError, TypeError, ValueError): return False, "playout heartbeat timestamp is invalid"
    if age < -30 or age > max_age: return False, "playout heartbeat is outside the accepted age window"
    return True, "fresh active playout heartbeat"

_MAX_STATUS_BYTES = 64_000

def _read_status_document(path: str | Path, *, max_bytes: int = _MAX_STATUS_BYTES) -> dict:
    """Read a bounded regular status file without following a final symlink."""
    target = Path(path)
    if not target.is_absolute():
        raise ValueError("runtime status path must be absolute")
    for component in (target, *target.parents):
        if component.is_symlink():
            raise PermissionError("runtime status path must not contain symbolic links")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("runtime status must be a regular file")
        if info.st_size > max_bytes:
            raise ValueError("runtime status exceeds the safe read limit")
        chunks = []
        remaining = max_bytes + 1
        while remaining:
            chunk = os.read(fd, min(8192, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > max_bytes:
            raise ValueError("runtime status exceeds the safe read limit")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("runtime status must be a JSON object")
        return value
    finally:
        os.close(fd)

def _read_runtime_status(env: dict[str, str], max_age: int) -> dict:
    live_path = env.get("RF983_LIVE_STATUS_FILE")
    path = live_path or env.get("RF983_PLAYOUT_STATUS_FILE", "/var/lib/rf983/playout-status.json")
    try:
        value = _read_status_document(path)
        if live_path and value.get("schema_version") != 1:
            raise ValueError("invalid live status schema")
        state = value.get("state", value.get("status"))
        if state not in STATES and state != "on_air":
            raise ValueError("invalid runtime status state")
        stamp = value.get("updated_at")
        if not isinstance(stamp, str) or len(stamp) > 64:
            raise ValueError("runtime status timestamp is missing or invalid")
        updated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if updated.tzinfo is None or updated.utcoffset() is None:
            raise ValueError("runtime status timestamp must include a timezone")
        age = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
        if age < -5:
            raise ValueError("runtime status timestamp is in the future")
        value["stale"] = age > max_age
        value["age_seconds"] = round(max(0.0, age), 1)
        return value
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return {"state":"offline","updated_at":None,"stale":True,"age_seconds":None}

def _command_check(name: str, command: list[str], env: dict[str, str]) -> dict:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False, env=env)
        return {"name":name,"ok":result.returncode == 0,"detail":"passed" if result.returncode == 0 else f"failed (exit {result.returncode})"}
    except (OSError, subprocess.SubprocessError): return {"name":name,"ok":False,"detail":"could not execute check"}

def _configured_stream_url(env: dict[str, str], explicit: str | None = None) -> str:
    """Prefer the documented public URL; retain STREAM_URL for legacy installs."""
    requested = (explicit or "").strip()
    return requested or (env.get("RF983_PUBLIC_STREAM_URL") or env.get("STREAM_URL") or "").strip()


def build_report(env: dict[str, str] | None = None, *, control_url: str = "http://127.0.0.1:8783/health",
                 stream_url: str | None = None, require_audio: bool = False, max_status_age: int = 30) -> dict:
    env = dict(os.environ if env is None else env)
    checks = []
    preflight = run_preflight(env)
    checks.append({"name":"playout_preflight","ok":preflight["ok"],"detail":"passed" if preflight["ok"] else "one or more preflight gates failed","checks":preflight["checks"]})
    snapshot = _read_runtime_status(env, max_status_age)
    status_ok, status_detail = evaluate_runtime_status(snapshot, max_status_age)
    checks.append({"name":"runtime_status","ok":status_ok,"detail":status_detail})
    control_command = [sys.executable,str(ROOT/"ops"/"control_api_check.py"),"--url",control_url]
    if require_audio: control_command.append("--require-audio")
    checks.append(_command_check("control_api",control_command,env))
    stream_url = _configured_stream_url(env, stream_url)
    if stream_url:
        checks.append(_command_check("public_stream",[sys.executable,str(ROOT/"ops"/"stream_healthcheck.py")],{**env,"STREAM_URL":stream_url}))
    else: checks.append({"name":"public_stream","ok":False,"detail":"RF983_PUBLIC_STREAM_URL (or legacy STREAM_URL) is not configured; public listener check not run"})
    return {"ok":all(c["ok"] for c in checks),"generated_at":datetime.now(timezone.utc).isoformat(),"checks":checks}

def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-url",default="http://127.0.0.1:8783/health")
    parser.add_argument("--stream-url",default=os.environ.get("STREAM_URL",""))
    parser.add_argument("--require-audio",action="store_true")
    parser.add_argument("--max-status-age",type=int,default=30)
    args=parser.parse_args()
    if args.max_status_age < 1: parser.error("--max-status-age must be positive")
    report=build_report(control_url=args.control_url,stream_url=args.stream_url,require_audio=args.require_audio,max_status_age=args.max_status_age)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report["ok"] else 1
if __name__ == "__main__": raise SystemExit(main())
