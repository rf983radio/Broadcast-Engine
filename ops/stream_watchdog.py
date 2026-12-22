#!/usr/bin/env python3
"""Continuously decode-check RF983's public stream and record local incidents.

The watchdog is deliberately self-hosted and local-only: it does not call
external notification services or restart the publisher on listener failures.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _finite_number(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _validate_listener_url(url: str) -> None:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("listener URL must be an absolute HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("listener URL must not contain embedded credentials")
        if parsed.query:
            raise ValueError("listener URL must not contain query parameters")
        if parsed.fragment:
            raise ValueError("listener URL must not contain a fragment")
        # Accessing port validates malformed and out-of-range ports.
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("listener URL contains an invalid port")
    except (TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("listener URL"):
            raise
        raise ValueError("listener URL is invalid") from exc


def _validate_private_output(path: Path, name: str) -> None:
    """Require an absolute path with no symlink components or non-file target."""
    if not path.is_absolute():
        raise ValueError(f"{name} path must be absolute")
    for component in (path, *path.parents):
        try:
            if component.is_symlink():
                raise ValueError(f"{name} path must not contain symbolic links")
        except OSError as exc:
            raise ValueError(f"{name} path could not be inspected") from exc
    if path.exists() and not path.is_file():
        raise ValueError(f"{name} target must be a regular file")


def _silence_metrics(stderr: str, duration: float) -> dict:
    """Measure detected continuous silence intervals from FFmpeg output."""
    start_pattern = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
    end_pattern = re.compile(
        r"silence_end:\s*(-?\d+(?:\.\d+)?).*?silence_duration:\s*(\d+(?:\.\d+)?)"
    )
    pending_start = None
    intervals = []
    for line in stderr.splitlines():
        start = start_pattern.search(line)
        if start:
            try:
                pending_start = max(0.0, min(duration, float(start.group(1))))
            except ValueError:
                pending_start = None
        end = end_pattern.search(line)
        if end and pending_start is not None:
            try:
                reported = max(0.0, float(end.group(2)))
                intervals.append(reported)
            except ValueError:
                pass
            pending_start = None
    if pending_start is not None:
        intervals.append(max(0.0, duration - pending_start))
    return {
        "silence_seconds": round(min(duration, sum(intervals)), 3),
        "max_silence_seconds": round(min(duration, max(intervals, default=0.0)), 3),
        "silence_intervals": len(intervals),
    }


def decode_sample(url: str, duration: float, timeout: float,
                  ffmpeg: str = "ffmpeg",
                  runner: Callable = subprocess.run,
                  max_silence_seconds: float = 3.0) -> dict:
    """Return a URL-free result after decoding one listener sample."""
    _validate_listener_url(url)
    duration = _finite_number(duration, "sample duration")
    timeout = _finite_number(timeout, "timeout")
    max_silence_seconds = _finite_number(max_silence_seconds, "maximum silence")
    if not 1 <= duration <= 120:
        raise ValueError("sample duration must be between 1 and 120 seconds")
    if timeout <= duration or timeout > 600:
        raise ValueError("timeout must exceed sample duration and be at most 600 seconds")
    if not 0.5 <= max_silence_seconds <= 120:
        raise ValueError("maximum silence must be between 0.5 and 120 seconds")

    command = [
        ffmpeg, "-hide_banner", "-loglevel", "info", "-nostdin",
        "-rw_timeout", str(int(timeout * 1_000_000)),
        "-i", url, "-t", str(duration), "-map", "0:a:0", "-vn",
        "-af", "silencedetect=noise=-50dB:d=0.5",
        "-progress", "pipe:1", "-nostats", "-f", "null", "-",
    ]
    started = time.monotonic()
    try:
        result = runner(command, capture_output=True, text=True,
                        timeout=timeout + 5, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("audio decode sample timed out") from exc
    elapsed = max(time.monotonic() - started, 0.0)
    decoded_us = []
    for line in (result.stdout or "").splitlines():
        key, sep, value = line.partition("=")
        if sep and key == "out_time_us":
            try:
                decoded_us.append(int(value))
            except ValueError:
                pass
    decoded = max(decoded_us, default=0) / 1_000_000
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg decode failed (exit {result.returncode})")
    if decoded < duration * 0.90:
        raise RuntimeError("audio decode sample ended or stalled before its acceptance window")
    silence = _silence_metrics(result.stderr or "", duration)
    if silence["max_silence_seconds"] > max_silence_seconds:
        raise RuntimeError("public stream contains an excessive continuous silence interval")
    return {"ok": True, "decoded_seconds": round(decoded, 3),
            "elapsed_seconds": round(elapsed, 3), "audio_decoded": True,
            "silence_seconds": silence["silence_seconds"],
            "max_silence_seconds": silence["max_silence_seconds"],
            "silence_intervals": silence["silence_intervals"],
            "silence_limit_seconds": round(max_silence_seconds, 3),
            "silence_checked": True}


class HealthMachine:
    """Apply consecutive-failure/recovery hysteresis to probe outcomes."""
    def __init__(self, failure_threshold: int = 2, recovery_threshold: int = 2):
        if (isinstance(failure_threshold, bool) or isinstance(recovery_threshold, bool)
                or not isinstance(failure_threshold, int) or not isinstance(recovery_threshold, int)
                or failure_threshold < 1 or recovery_threshold < 1):
            raise ValueError("thresholds must be positive integers")
        self.failure_threshold = failure_threshold
        self.recovery_threshold = recovery_threshold
        self.state = "starting"
        self.failures = 0
        self.successes = 0
        self.last_error = None

    def observe(self, ok: bool, error: str | None = None) -> dict | None:
        previous = self.state
        if ok:
            self.successes += 1
            self.failures = 0
            self.last_error = None
            if self.state in {"offline", "degraded", "recovering", "starting"}:
                self.state = "healthy" if self.successes >= self.recovery_threshold or previous == "starting" else "recovering"
        else:
            self.failures += 1
            self.successes = 0
            self.last_error = error or "listener decode check failed"
            self.state = "offline" if self.failures >= self.failure_threshold else "degraded"
        if self.state == previous:
            return None
        return {"event": "state_changed", "from": previous, "to": self.state,
                "at": utc_now(), "consecutive_failures": self.failures,
                "consecutive_successes": self.successes,
                "reason": self.last_error}


def _atomic_json(path: Path, value: dict) -> None:
    _validate_private_output(path, "status")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _append_event(path: Path, event: dict) -> None:
    _validate_private_output(path, "event log")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("event log target must be a regular file")
        # Appending through a hard link would also mutate every other pathname
        # referencing this inode. Event logs must be private, single-link files.
        if info.st_nlink != 1:
            raise ValueError("event log target must not have hard links")
        os.fchmod(fd, 0o600)
        payload = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("event log write made no progress")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def run_watchdog(url: str, *, interval: float = 30, sample_duration: float = 8,
                 timeout: float = 20, failure_threshold: int = 2,
                 recovery_threshold: int = 2, max_silence_seconds: float = 3.0,
                 status_path: str,
                 event_path: str,
                 probe: Callable = decode_sample,
                 sleeper: Callable[[float], None] = time.sleep,
                 stop: Callable[[], bool] = lambda: False,
                 max_cycles: int | None = None) -> dict:
    _validate_listener_url(url)
    interval = _finite_number(interval, "interval")
    sample_duration = _finite_number(sample_duration, "sample duration")
    timeout = _finite_number(timeout, "timeout")
    max_silence_seconds = _finite_number(max_silence_seconds, "maximum silence")
    if not 1 <= interval <= 3600:
        raise ValueError("interval must be between 1 and 3600 seconds")
    if not 1 <= sample_duration <= 120:
        raise ValueError("sample duration must be between 1 and 120 seconds")
    if timeout <= sample_duration or timeout > 600:
        raise ValueError("timeout must exceed sample duration and be at most 600 seconds")
    if not 0.5 <= max_silence_seconds <= 120:
        raise ValueError("maximum silence must be between 0.5 and 120 seconds")
    if max_cycles is not None and (isinstance(max_cycles, bool) or not isinstance(max_cycles, int) or max_cycles < 1):
        raise ValueError("max_cycles must be a positive integer")
    machine = HealthMachine(failure_threshold, recovery_threshold)
    status_file, events_file = Path(status_path), Path(event_path)
    _validate_private_output(status_file, "status")
    _validate_private_output(events_file, "event log")
    if status_file == events_file:
        raise ValueError("status and event log paths must be different")
    cycles = 0
    _atomic_json(status_file, {"service": "rf983-stream-watchdog", "state": "starting",
                               "updated_at": utc_now(), "checks": 0})
    while not stop() and (max_cycles is None or cycles < max_cycles):
        checked_at = utc_now()
        try:
            result = probe(url, sample_duration, timeout, max_silence_seconds=max_silence_seconds)
            ok, error = bool(result.get("ok")), None
        except Exception as exc:
            ok, error = False, type(exc).__name__
            result = {"ok": False}
        transition = machine.observe(ok, error)
        cycles += 1
        snapshot = {
            "service": "rf983-stream-watchdog", "state": machine.state,
            "updated_at": utc_now(), "last_checked_at": checked_at,
            "checks": cycles, "consecutive_failures": machine.failures,
            "consecutive_successes": machine.successes,
            "last_error": machine.last_error,
            "last_probe": result if ok else {"ok": False},
        }
        _atomic_json(status_file, snapshot)
        if transition:
            _append_event(events_file, transition)
        if max_cycles is None or cycles < max_cycles:
            if not stop():
                sleeper(interval)
    snapshot["state"] = "stopped" if stop() else machine.state
    snapshot["updated_at"] = utc_now()
    _atomic_json(status_file, snapshot)
    return snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=(os.environ.get("RF983_PUBLIC_STREAM_URL") or os.environ.get("STREAM_URL", "")).strip())
    parser.add_argument("--interval", type=float, default=30)
    parser.add_argument("--sample-duration", type=float, default=8)
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--failure-threshold", type=int, default=2)
    parser.add_argument("--recovery-threshold", type=int, default=2)
    parser.add_argument("--max-silence-seconds", type=float,
                        default=os.environ.get("RF983_WATCHDOG_MAX_SILENCE_SECONDS", "3"),
                        help="maximum continuous public-stream silence accepted (default: 3 seconds)")
    parser.add_argument("--status", default=os.environ.get("RF983_WATCHDOG_STATUS", "/var/lib/rf983/watchdog-status.json"))
    parser.add_argument("--events", default=os.environ.get("RF983_WATCHDOG_EVENTS", "/var/log/rf983/watchdog-events.jsonl"))
    args = parser.parse_args()
    if not args.url:
        parser.error("provide --url or set RF983_PUBLIC_STREAM_URL")
    stopped = False
    def request_stop(signum, frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    try:
        snapshot = run_watchdog(
            args.url, interval=args.interval, sample_duration=args.sample_duration,
            timeout=args.timeout, failure_threshold=args.failure_threshold,
            recovery_threshold=args.recovery_threshold,
            max_silence_seconds=args.max_silence_seconds, status_path=args.status,
            event_path=args.events, stop=lambda: stopped,
        )
    except (OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    return 0 if snapshot["state"] in {"healthy", "stopped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
