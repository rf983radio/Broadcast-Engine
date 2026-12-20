#!/usr/bin/env python3
"""Independent, bounded RF983 listener-path and playout heartbeat monitor."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from playout_status import RuntimeStatus
from stream_probe import probe_stream

RUNNING = True


def _stop(_signum, _frame):
    global RUNNING
    RUNNING = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def probe_control(url: str, timeout: float = 4.0) -> dict:
    """Check the local unauthenticated health endpoint without sending secrets."""
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "RF983-Monitor/1.0"})
    try:
        with urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                return {"ok": False, "detail": "control endpoint returned an unexpected status"}
            payload = json.loads(response.read(16384).decode("utf-8"))
        ok = isinstance(payload, dict) and payload.get("ok") is True
        live = payload.get("live_status") if isinstance(payload, dict) else None
        connected = payload.get("audio_pipeline") if isinstance(payload, dict) else None
        ok = bool(ok and live == "playing" and connected == "connected")
        return {"ok": ok, "detail": "control API confirms active playout" if ok else "control API does not confirm active playout"}
    except Exception as exc:
        return {"ok": False, "detail": f"control check failed ({type(exc).__name__})"}


def evaluate_snapshot(runtime: dict, control: dict, stream: dict) -> dict:
    state = runtime.get("state", "unknown")
    runtime_ok = state == "playing" and not runtime.get("stale", True)
    checks = [
        {"name": "runtime_heartbeat", "ok": runtime_ok,
         "detail": "fresh playing heartbeat" if runtime_ok else "playout heartbeat is stale or not playing"},
        {"name": "control_api", "ok": bool(control.get("ok")),
         "detail": str(control.get("detail", "control check unavailable"))[:160]},
        {"name": "public_stream", "ok": bool(stream.get("ok")),
         "detail": "public endpoint returned a recognised audio sample" if stream.get("ok") else "public audio sample verification failed"},
    ]
    return {
        "ok": all(check["ok"] for check in checks),
        "status": "healthy" if all(check["ok"] for check in checks) else "degraded",
        "checked_at": _now(),
        "checks": checks,
    }


def run_once(env: dict[str, str] | None = None, *,
             control_probe_fn: Callable = probe_control,
             stream_probe_fn: Callable = probe_stream) -> dict:
    config = dict(os.environ if env is None else env)
    status_path = config.get("RF983_PLAYOUT_STATUS_FILE", "/var/lib/rf983/playout-status.json")
    control_url = config.get("RF983_MONITOR_CONTROL_URL", "http://127.0.0.1:8783/health")
    stream_url = config.get("RF983_PUBLIC_STREAM_URL", "").strip()
    timeout = float(config.get("RF983_MONITOR_TIMEOUT", "8"))
    runtime = RuntimeStatus.read(status_path, stale_after_seconds=int(config.get("RF983_MONITOR_MAX_STATUS_AGE", "30")))
    control = control_probe_fn(control_url, timeout=min(timeout, 5.0))
    if stream_url:
        try:
            stream = stream_probe_fn(stream_url, timeout=timeout, max_bytes=32768)
        except Exception as exc:
            stream = {"ok": False, "message": type(exc).__name__}
    else:
        stream = {"ok": False, "message": "not configured"}
    report = evaluate_snapshot(runtime, control, stream)
    report["checks"][0]["detail"] = (
        "fresh playing heartbeat" if report["checks"][0]["ok"]
        else "playout heartbeat is stale or not playing"
    )
    report["configuration"] = {
        "control_endpoint_configured": bool(control_url),
        "public_stream_configured": bool(stream_url),
        "runtime_status_configured": bool(status_path),
    }
    return report


def update_history(report: dict, previous: dict | None) -> dict:
    """Keep a bounded transition log; repeated failures update one active incident."""
    history = list((previous or {}).get("history", []))[-99:]
    old_ok = (previous or {}).get("ok")
    if old_ok is None or old_ok != report["ok"]:
        history.append({
            "at": report["checked_at"],
            "event": "recovered" if report["ok"] else "incident_opened",
            "status": report["status"],
        })
    elif not report["ok"] and history:
        last = history[-1]
        if last.get("event") == "incident_opened":
            last["last_seen"] = report["checked_at"]
            last["occurrences"] = int(last.get("occurrences", 1)) + 1
    report["history"] = history[-100:]
    return report


def write_report(path: str | Path, report: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run one monitoring cycle and exit")
    parser.add_argument("--interval", type=int, default=int(os.environ.get("RF983_MONITOR_INTERVAL", "30")))
    parser.add_argument("--report", default=os.environ.get("RF983_MONITOR_REPORT_FILE", "/var/lib/rf983/monitor-report.json"))
    args = parser.parse_args()
    if not 15 <= args.interval <= 3600:
        parser.error("--interval must be between 15 and 3600 seconds")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    previous = None
    target = Path(args.report)
    if target.exists():
        try:
            previous = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(previous, dict):
                previous = None
        except (OSError, ValueError):
            previous = None
    while RUNNING:
        report = update_history(run_once(), previous)
        try:
            write_report(target, report)
        except OSError:
            print("RF983 monitor could not persist its report", file=sys.stderr)
            return 1
        print("RF983 monitor: " + report["status"], flush=True)
        if args.once:
            return 0 if report["ok"] else 1
        previous = report
        deadline = time.monotonic() + args.interval
        while RUNNING and time.monotonic() < deadline:
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
