#!/usr/bin/env python3
"""Run a single RF983 host acceptance report without exposing secrets."""
from __future__ import annotations
import argparse, json, os, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from playout_status import RuntimeStatus
sys.path.insert(0, str(ROOT / "ops"))
from playout_preflight import run_preflight

def evaluate_runtime_status(snapshot: dict, max_age: int = 30,
                            now: datetime | None = None) -> tuple[bool, str]:
    state = snapshot.get("state", snapshot.get("status", "unknown"))
    if state not in {"playing", "on_air"}:
        return False, f"playout is not actively feeding audio (state={state})"
    if snapshot.get("stale") is True:
        return False, "playout heartbeat is stale"
    try:
        timestamp = datetime.fromisoformat(snapshot["updated_at"])
        if timestamp.tzinfo is None: raise ValueError("timezone missing")
        age = ((now or datetime.now(timezone.utc)) - timestamp.astimezone(timezone.utc)).total_seconds()
    except (KeyError, TypeError, ValueError):
        return False, "playout heartbeat timestamp is invalid"
    if age < -30 or age > max_age: return False, "playout heartbeat is outside the accepted age window"
    return True, "fresh active playout heartbeat"

def _read_runtime_status(env: dict[str, str], max_age: int) -> dict:
    live_path = env.get("RF983_LIVE_STATUS_FILE")
    if live_path:
        try:
            value = json.loads(Path(live_path).read_text(encoding="utf-8"))
            if not isinstance(value, dict) or value.get("schema_version") != 1:
                raise ValueError("invalid live status")
            updated = datetime.fromisoformat(value["updated_at"])
            if updated.tzinfo is None: raise ValueError("timezone missing")
            age = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
            value["stale"] = age < -5 or age > max_age
            return value
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return {"status":"offline","updated_at":None,"stale":True}
    path = env.get("RF983_PLAYOUT_STATUS_FILE", "/var/lib/rf983/playout-status.json")
    return RuntimeStatus.read(path, stale_after_seconds=max_age)

def _command_check(name: str, command: list[str], env: dict[str, str]) -> dict:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False, env=env)
        return {"name":name,"ok":result.returncode == 0,
                "detail":"passed" if result.returncode == 0 else f"failed (exit {result.returncode})"}
    except (OSError, subprocess.SubprocessError):
        return {"name":name,"ok":False,"detail":"could not execute check"}

def build_report(env: dict[str, str] | None = None, *,
                 control_url: str = "http://127.0.0.1:8783/health",
                 stream_url: str | None = None, require_audio: bool = False,
                 max_status_age: int = 30) -> dict:
    env = dict(os.environ if env is None else env)
    checks = []
    preflight = run_preflight(env)
    checks.append({"name":"playout_preflight","ok":preflight["ok"],
                   "detail":"passed" if preflight["ok"] else "one or more preflight gates failed",
                   "checks":preflight["checks"]})
    snapshot = _read_runtime_status(env, max_status_age)
    status_ok, status_detail = evaluate_runtime_status(snapshot, max_status_age)
    checks.append({"name":"runtime_status","ok":status_ok,"detail":status_detail})
    control_command = [sys.executable,str(ROOT/"ops"/"control_api_check.py"),"--url",control_url]
    if require_audio: control_command.append("--require-audio")
    checks.append(_command_check("control_api",control_command,env))
    stream_url = (stream_url or env.get("STREAM_URL","")).strip()
    if stream_url:
        checks.append(_command_check("public_stream",
            [sys.executable,str(ROOT/"ops"/"stream_healthcheck.py")],{**env,"STREAM_URL":stream_url}))
    else:
        checks.append({"name":"public_stream","ok":False,
                       "detail":"STREAM_URL is not configured; public listener check not run"})
    return {"ok":all(c["ok"] for c in checks),"generated_at":datetime.now(timezone.utc).isoformat(),"checks":checks}

def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-url",default="http://127.0.0.1:8783/health")
    parser.add_argument("--stream-url",default=os.environ.get("STREAM_URL",""))
    parser.add_argument("--require-audio",action="store_true")
    parser.add_argument("--max-status-age",type=int,default=30)
    args=parser.parse_args()
    if args.max_status_age < 1: parser.error("--max-status-age must be positive")
    report=build_report(control_url=args.control_url,stream_url=args.stream_url,
                        require_audio=args.require_audio,max_status_age=args.max_status_age)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report["ok"] else 1
if __name__ == "__main__": raise SystemExit(main())
