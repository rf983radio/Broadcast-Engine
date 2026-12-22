#!/usr/bin/env python3
"""Independent, bounded RF983 listener-path and playout heartbeat monitor."""
from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
import signal
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from playout_status import RuntimeStatus
from stream_probe import probe_stream

RUNNING = True
DEFAULT_STATUS_PATH = "/var/lib/rf983/playout-status.json"
DEFAULT_CONTROL_URL = "http://127.0.0.1:8783/health"
DEFAULT_TIMEOUT = 8.0
DEFAULT_MAX_STATUS_AGE = 30


def _stop(_signum, _frame):
    global RUNNING
    RUNNING = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _bounded_float(raw: str, *, minimum: float, maximum: float) -> float:
    value = float(raw)
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("outside_allowed_range")
    return value


def _bounded_int(raw: str, *, minimum: int, maximum: int) -> int:
    # Reject fractional, boolean-like and whitespace-only values explicitly.
    value = int(raw)
    if str(raw).strip() not in {str(value), f"+{value}"}:
        raise ValueError("not_an_integer")
    if not minimum <= value <= maximum:
        raise ValueError("outside_allowed_range")
    return value


def _valid_http_url(value: str, *, loopback_only: bool = False) -> bool:
    """Accept credential-free HTTP(S) URLs; the control API must remain local."""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.query or parsed.fragment:
            return False
        # Accessing .port also validates malformed and out-of-range ports.
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return False
        if loopback_only:
            host = parsed.hostname.lower().rstrip(".")
            if host == "localhost":
                return True
            try:
                return ipaddress.ip_address(host).is_loopback
            except ValueError:
                return False
        return True
    except (TypeError, ValueError):
        return False


class _RejectControlRedirects(HTTPRedirectHandler):
    """Keep the loopback-only control probe on its originally validated host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_control(url: str, timeout: float = 4.0) -> dict:
    """Check the local unauthenticated health endpoint without sending secrets."""
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "RF983-Monitor/1.0"})
    try:
        # urllib's default opener follows redirects. Do not allow a loopback
        # health endpoint to redirect this monitor to a non-loopback host.
        opener = build_opener(_RejectControlRedirects())
        with opener.open(request, timeout=timeout) as response:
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
    """Run one bounded monitoring cycle; bad configuration is a reported failure."""
    config = dict(os.environ if env is None else env)
    status_path = config.get("RF983_PLAYOUT_STATUS_FILE", DEFAULT_STATUS_PATH).strip()
    control_url = config.get("RF983_MONITOR_CONTROL_URL", DEFAULT_CONTROL_URL).strip()
    stream_url = config.get("RF983_PUBLIC_STREAM_URL", "").strip()
    config_errors: list[str] = []

    try:
        timeout = _bounded_float(config.get("RF983_MONITOR_TIMEOUT", str(DEFAULT_TIMEOUT)),
                                 minimum=1.0, maximum=60.0)
    except (TypeError, ValueError, OverflowError):
        timeout = DEFAULT_TIMEOUT
        config_errors.append("monitor_timeout_invalid")

    try:
        max_status_age = _bounded_int(config.get("RF983_MONITOR_MAX_STATUS_AGE", str(DEFAULT_MAX_STATUS_AGE)),
                                      minimum=5, maximum=600)
    except (TypeError, ValueError, OverflowError):
        max_status_age = DEFAULT_MAX_STATUS_AGE
        config_errors.append("heartbeat_age_invalid")

    if not status_path or not Path(status_path).is_absolute():
        config_errors.append("heartbeat_path_invalid")
        runtime = {"state": "unknown", "stale": True}
    else:
        try:
            runtime = RuntimeStatus.read(status_path, stale_after_seconds=max_status_age)
        except (OSError, ValueError, TypeError):
            runtime = {"state": "unknown", "stale": True}
            config_errors.append("heartbeat_unreadable")

    if not _valid_http_url(control_url, loopback_only=True):
        config_errors.append("control_url_invalid")
        control = {"ok": False, "detail": "control endpoint configuration is invalid"}
    else:
        control = control_probe_fn(control_url, timeout=min(timeout, 5.0))

    if not stream_url:
        stream = {"ok": False, "message": "not configured"}
    elif not _valid_http_url(stream_url):
        config_errors.append("public_stream_url_invalid")
        stream = {"ok": False, "message": "public stream endpoint configuration is invalid"}
    else:
        try:
            stream = stream_probe_fn(stream_url, timeout=timeout, max_bytes=32768)
        except Exception as exc:
            stream = {"ok": False, "message": type(exc).__name__}

    report = evaluate_snapshot(runtime, control, stream)
    report["checks"].append({
        "name": "monitor_configuration",
        "ok": not config_errors,
        "detail": "monitor configuration is valid" if not config_errors
        else "invalid monitor configuration: " + ", ".join(sorted(set(config_errors))),
    })
    report["ok"] = all(item["ok"] for item in report["checks"])
    report["status"] = "healthy" if report["ok"] else "degraded"
    report["configuration"] = {
        "control_endpoint_configured": _valid_http_url(control_url, loopback_only=True),
        "public_stream_configured": bool(stream_url) and _valid_http_url(stream_url),
        "runtime_status_configured": bool(status_path) and Path(status_path).is_absolute(),
    }
    return report


def update_history(report: dict, previous: dict | None) -> dict:
    """Keep a bounded transition log without trusting the prior report's shape."""
    raw_history = previous.get("history") if isinstance(previous, dict) else None
    history = []
    if isinstance(raw_history, list):
        for item in raw_history[-99:]:
            if not isinstance(item, dict):
                continue
            event = item.get("event")
            if not isinstance(event, str) or event not in {"incident_opened", "recovered"}:
                continue
            clean = {
                "event": event,
                "at": str(item.get("at", ""))[:64],
                "status": str(item.get("status", ""))[:32],
            }
            if event == "incident_opened" and "last_seen" in item:
                clean["last_seen"] = str(item["last_seen"])[:64]
            occurrences = item.get("occurrences", 1)
            if isinstance(occurrences, int) and not isinstance(occurrences, bool):
                clean["occurrences"] = min(1_000_000, max(1, occurrences))
            elif event == "incident_opened":
                clean["occurrences"] = 1
            history.append(clean)

    old_ok = previous.get("ok") if isinstance(previous, dict) else None
    if not isinstance(old_ok, bool):
        old_ok = None
    current_ok = report.get("ok") is True
    if old_ok is None:
        # The first healthy sample establishes a baseline; it is not a
        # recovery because this monitor has not observed an incident yet.
        if not current_ok:
            history.append({
                "at": str(report.get("checked_at", ""))[:64],
                "event": "incident_opened",
                "status": str(report.get("status", ""))[:32],
                "occurrences": 1,
            })
    elif old_ok != current_ok:
        history.append({
            "at": str(report.get("checked_at", ""))[:64],
            "event": "recovered" if current_ok else "incident_opened",
            "status": str(report.get("status", ""))[:32],
            **({"occurrences": 1} if not current_ok else {}),
        })
    elif not current_ok:
        if not history or history[-1]["event"] != "incident_opened":
            history.append({
                "at": str(report.get("checked_at", ""))[:64],
                "event": "incident_opened",
                "status": str(report.get("status", ""))[:32],
                "occurrences": 1,
            })
        else:
            last = history[-1]
            last["last_seen"] = str(report.get("checked_at", ""))[:64]
            last["occurrences"] = min(1_000_000, last.get("occurrences", 1) + 1)
    report["history"] = history[-100:]
    return report


def validate_report_path(path: str | Path, *, protected_paths=()) -> Path:
    """Require a private absolute report target separate from protected runtime files."""
    target = Path(path)
    if not target.is_absolute() or target == Path(target.anchor):
        raise ValueError("monitor report path must be an absolute file path")
    for component in (target, *target.parents):
        try:
            if component.is_symlink():
                raise ValueError("monitor report path must not contain symbolic links")
        except OSError as exc:
            raise ValueError("monitor report path could not be inspected") from exc
    if target.exists() and not target.is_file():
        raise ValueError("monitor report target must be a regular file")
    resolved = target.resolve(strict=False)
    for protected in protected_paths:
        protected_path = Path(protected)
        if not protected_path.is_absolute():
            continue
        if resolved == protected_path.resolve(strict=False):
            raise ValueError("monitor report path must not overwrite the playout heartbeat")
    return target


def write_report(path: str | Path, report: dict, *, protected_paths=()) -> None:
    target = validate_report_path(path, protected_paths=protected_paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Re-check after directory creation and immediately before creating the
    # temporary file so a newly introduced symlink cannot redirect the write.
    target = validate_report_path(target, protected_paths=protected_paths)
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
    parser.add_argument("--interval", type=int, default=os.environ.get("RF983_MONITOR_INTERVAL", "30"))
    parser.add_argument("--report", default=os.environ.get("RF983_MONITOR_REPORT_FILE", "/var/lib/rf983/monitor-report.json"))
    args = parser.parse_args()
    if not 15 <= args.interval <= 3600:
        parser.error("--interval must be between 15 and 3600 seconds")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    previous = None
    status_path = os.environ.get("RF983_PLAYOUT_STATUS_FILE", DEFAULT_STATUS_PATH).strip()
    try:
        target = validate_report_path(args.report, protected_paths=(status_path,))
    except (OSError, ValueError) as exc:
        print(f"RF983 monitor report path rejected: {exc}", file=sys.stderr)
        return 2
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
            write_report(target, report, protected_paths=(status_path,))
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
