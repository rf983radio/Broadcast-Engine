#!/usr/bin/env python3
"""Guarded, operator-invoked recovery for the local RF983 playout service.

Public listener failures are deliberately not sufficient to trigger a restart:
DNS, routing, firewall, listener-server and encoder faults are indistinguishable
from an external probe alone. This controller only considers the local systemd
ActiveState and defaults to dry-run. It never restarts the control API, host,
network stack, or unrelated units.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

ALLOWED_UNIT = "rf983-playout.service"
DEFAULT_STATE = Path("/var/lib/rf983/recovery-controller.json")
DEFAULT_LOCK = Path("/var/lib/rf983/recovery-controller.lock")
WINDOW_SECONDS = 900
MAX_ATTEMPTS = 3
BASE_COOLDOWN_SECONDS = 30
MAX_COOLDOWN_SECONDS = 300
MIN_ATTEMPT_SPACING_SECONDS = 10
VALID_ACTIVE_STATES = {"inactive", "failed"}


def _utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _empty_state() -> dict:
    return {"schema_version": 1, "attempts": [], "last_attempt": None}


def _load_state(path: Path) -> dict:
    try:
        if path.stat().st_size > 32_000:
            raise ValueError("state_file_too_large")
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty_state()
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("recovery_state_unreadable") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("recovery_state_schema_invalid")
    attempts = value.get("attempts")
    if not isinstance(attempts, list) or len(attempts) > 1000:
        raise ValueError("recovery_state_attempts_invalid")
    clean = []
    for item in attempts:
        if type(item) not in (int, float) or not 0 <= item < 10**12:
            raise ValueError("recovery_state_attempt_timestamp_invalid")
        clean.append(float(item))
    last = value.get("last_attempt")
    if last is not None and (type(last) not in (int, float) or not 0 <= last < 10**12):
        raise ValueError("recovery_state_last_attempt_invalid")
    return {"schema_version": 1, "attempts": clean, "last_attempt": last}


def _write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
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


def _systemd_active_state(unit: str, runner: Callable = subprocess.run,
                          timeout: float = 5.0) -> str:
    if unit != ALLOWED_UNIT:
        raise ValueError("unit_not_allowlisted")
    try:
        result = runner(
            ["systemctl", "show", "--property=ActiveState", "--value", unit],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("systemd_state_query_failed") from exc
    if result.returncode != 0:
        raise RuntimeError("systemd_state_query_failed")
    value = (result.stdout or "").strip()
    if value not in {"active", "inactive", "failed", "activating", "deactivating", "reloading"}:
        raise RuntimeError("systemd_state_unknown")
    return value


def recovery_decision(state: dict, active_state: str, now: float) -> dict:
    """Pure decision function. No process or filesystem changes occur here."""
    if active_state == "active":
        return {"eligible": False, "reason": "service_already_active", "retry_after": 0}
    if active_state not in VALID_ACTIVE_STATES:
        return {"eligible": False, "reason": "service_state_not_safe_to_restart", "retry_after": 0}
    recent = [float(item) for item in state["attempts"] if now - float(item) < WINDOW_SECONDS]
    if any(item > now + 30 for item in recent):
        return {"eligible": False, "reason": "recovery_state_clock_invalid", "retry_after": 0}
    if len(recent) >= MAX_ATTEMPTS:
        oldest = min(recent)
        return {"eligible": False, "reason": "circuit_breaker_open",
                "retry_after": max(0, int(WINDOW_SECONDS - (now - oldest)))}
    last = state.get("last_attempt")
    if last is not None and float(last) > now + 30:
        return {"eligible": False, "reason": "recovery_state_clock_invalid", "retry_after": 0}
    if last is not None:
        age = now - float(last)
        if age < MIN_ATTEMPT_SPACING_SECONDS:
            return {"eligible": False, "reason": "minimum_spacing_guard",
                    "retry_after": int(MIN_ATTEMPT_SPACING_SECONDS - age)}
        cooldown = min(MAX_COOLDOWN_SECONDS, BASE_COOLDOWN_SECONDS * (2 ** max(0, len(recent) - 1)))
        if age < cooldown:
            return {"eligible": False, "reason": "backoff_cooldown",
                    "retry_after": int(cooldown - age)}
    return {"eligible": True, "reason": "local_service_inactive", "retry_after": 0}


def run_controller(*, apply: bool = False, automatic: bool = False,
                   auto_recovery_enabled: bool = False, unit: str = ALLOWED_UNIT,
                   state_path: Path = DEFAULT_STATE, lock_path: Path = DEFAULT_LOCK,
                   now_fn: Callable[[], float] = time.time,
                   runner: Callable = subprocess.run) -> dict:
    if unit != ALLOWED_UNIT:
        raise ValueError("only the RF983 playout service is allowlisted")
    if automatic and not auto_recovery_enabled:
        return {
            "ok": True, "mode": "automatic_disabled", "unit": unit,
            "active_state": "not_checked", "action": "none",
            "reason": "automatic_recovery_disabled",
            "retry_after_seconds": 0, "attempts_in_window": 0,
        }
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"ok": False, "action": "none", "reason": "recovery_controller_locked"}
        state = _load_state(state_path)
        active_state = _systemd_active_state(unit, runner=runner)
        now = now_fn()
        decision = recovery_decision(state, active_state, now)
        # An inactive unit may have been deliberately stopped by an operator.
        # Scheduled recovery may only recover a failed unit, never undo a stop.
        if automatic and active_state == "inactive":
            decision = {
                "eligible": False,
                "reason": "inactive_service_not_auto_restarted",
                "retry_after": 0,
            }
        result = {
            "ok": not decision["eligible"] or not apply,
            "mode": "automatic_apply" if automatic and apply else "apply" if apply else "dry_run",
            "unit": unit,
            "active_state": active_state,
            "action": "restart" if decision["eligible"] and apply else
                      "restart_would_be_allowed" if decision["eligible"] else "none",
            "reason": decision["reason"],
            "retry_after_seconds": decision["retry_after"],
            "attempts_in_window": len([x for x in state["attempts"] if now - x < WINDOW_SECONDS]),
        }
        if decision["eligible"] and apply:
            # Persist the attempt before invoking systemd so a crash cannot
            # bypass the restart budget on the next invocation.
            recent = [float(item) for item in state["attempts"] if now - float(item) < WINDOW_SECONDS]
            state = {"schema_version": 1, "attempts": recent + [now], "last_attempt": now}
            _write_state(state_path, state)
            try:
                restarted = runner(
                    ["systemctl", "restart", ALLOWED_UNIT],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=30, check=False,
                )
                result["ok"] = restarted.returncode == 0
                result["action"] = "restart_requested" if result["ok"] else "restart_failed"
                if not result["ok"]:
                    result["reason"] = "systemd_restart_command_failed"
            except (OSError, subprocess.SubprocessError):
                result["ok"] = False
                result["action"] = "restart_failed"
                result["reason"] = "systemd_restart_command_failed"
        return result
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="actually request systemd restart; default is dry-run")
    parser.add_argument("--automatic", action="store_true",
                        help="mark this as scheduled recovery; requires RF983_AUTO_RECOVERY_ENABLED=1")
    parser.add_argument("--unit", default=ALLOWED_UNIT)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    args = parser.parse_args()
    if args.unit != ALLOWED_UNIT:
        parser.error(f"only {ALLOWED_UNIT} is permitted")
    if args.automatic and not args.apply:
        parser.error("--automatic requires --apply")
    try:
        automatic_enabled = os.environ.get("RF983_AUTO_RECOVERY_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
        report = run_controller(apply=args.apply, automatic=args.automatic,
                                auto_recovery_enabled=automatic_enabled, unit=args.unit,
                                state_path=args.state, lock_path=args.lock)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "action": "none",
                          "reason": str(exc) if str(exc).startswith("recovery_") else type(exc).__name__}))
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
