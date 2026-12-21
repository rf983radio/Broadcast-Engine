#!/usr/bin/env python3
"""Local Linux network egress sampler and 30-day traffic projection."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path

_INTERFACE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_SECONDS_PER_30_DAYS = 30 * 24 * 60 * 60
_BYTES_PER_GB = 1_000_000_000


def validate_interface(interface: str) -> str:
    if not isinstance(interface, str) or interface in {".", ".."} or not _INTERFACE.fullmatch(interface):
        raise ValueError("interface must be a valid Linux interface name (1-15 safe characters)")
    return interface


def read_tx_bytes(interface: str, sys_class_net: str | Path = "/sys/class/net") -> int:
    interface = validate_interface(interface)
    path = Path(sys_class_net) / interface / "statistics" / "tx_bytes"
    try:
        value = int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read transmit byte counter for {interface}: {exc}") from exc
    if value < 0:
        raise ValueError("transmit byte counter cannot be negative")
    return value


def build_egress_report(
    *,
    interface: str,
    tx_bytes: int,
    sampled_at: float,
    previous_state: dict | None = None,
    monthly_budget_gb: float | None = None,
    warning_threshold_percent: float = 80.0,
) -> tuple[dict, dict]:
    """Return a report and next state; inputs are raw kernel counter samples."""
    interface = validate_interface(interface)
    if isinstance(tx_bytes, bool) or not isinstance(tx_bytes, int) or tx_bytes < 0:
        raise ValueError("tx_bytes must be a non-negative integer")
    if isinstance(sampled_at, bool) or not isinstance(sampled_at, (int, float)) or not math.isfinite(sampled_at) or sampled_at <= 0:
        raise ValueError("sampled_at must be a positive finite timestamp")
    if monthly_budget_gb is not None:
        if isinstance(monthly_budget_gb, bool) or not isinstance(monthly_budget_gb, (int, float)) or not math.isfinite(monthly_budget_gb) or monthly_budget_gb <= 0:
            raise ValueError("monthly_budget_gb must be a positive finite number")
    if isinstance(warning_threshold_percent, bool) or not isinstance(warning_threshold_percent, (int, float)) or not math.isfinite(warning_threshold_percent) or not 0 < warning_threshold_percent <= 100:
        raise ValueError("warning_threshold_percent must be > 0 and <= 100")

    status = "baseline"
    delta_bytes = elapsed = rate_bps = projected_gb = None
    warning = False
    if previous_state is not None:
        if not isinstance(previous_state, dict):
            raise ValueError("previous state must be an object")
        if previous_state.get("interface") != interface:
            raise ValueError("state interface does not match requested interface")
        old_bytes = previous_state.get("tx_bytes")
        old_time = previous_state.get("sampled_at")
        if isinstance(old_bytes, bool) or not isinstance(old_bytes, int) or old_bytes < 0:
            raise ValueError("state tx_bytes is invalid")
        if isinstance(old_time, bool) or not isinstance(old_time, (int, float)) or not math.isfinite(old_time) or old_time <= 0:
            raise ValueError("state sampled_at is invalid")
        elapsed = sampled_at - old_time
        if elapsed <= 0:
            raise ValueError("sample timestamp must be later than previous sample")
        if tx_bytes < old_bytes:
            status = "counter_reset"
            elapsed = None
        else:
            status = "measured"
            delta_bytes = tx_bytes - old_bytes
            rate_bps = delta_bytes / elapsed
            projected_gb = rate_bps * _SECONDS_PER_30_DAYS / _BYTES_PER_GB
            if monthly_budget_gb is not None:
                warning = projected_gb >= monthly_budget_gb * warning_threshold_percent / 100

    report = {
        "schema_version": 1,
        "interface": interface,
        "status": status,
        "sample": {"tx_bytes": tx_bytes, "sampled_at": sampled_at},
        "interval": {
            "elapsed_seconds": None if elapsed is None else round(elapsed, 3),
            "transmitted_bytes": delta_bytes,
            "average_egress_kbps": None if rate_bps is None else round(rate_bps * 8 / 1000, 3),
        },
        "projection": {
            "thirty_day_egress_gb": None if projected_gb is None else round(projected_gb, 3),
            "monthly_budget_gb": monthly_budget_gb,
            "warning_threshold_percent": warning_threshold_percent,
            "budget_warning": warning,
        },
        "scope": (
            "interface TX counter includes all outbound traffic on this interface, not only RF983 audio; "
            "30-day projection extrapolates the latest sample interval and is not measured billing usage; "
            "counter resets, reboot and interface recreation require a fresh baseline"
        ),
    }
    next_state = {"schema_version": 1, "interface": interface, "tx_bytes": tx_bytes, "sampled_at": sampled_at}
    return report, next_state


def load_state(path: str | Path) -> dict | None:
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        state = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"state file is not valid JSON: {exc}") from exc
    if not isinstance(state, dict):
        raise ValueError("state file must contain a JSON object")
    return state


def save_state(path: str | Path, state: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True, help="Linux network interface to sample")
    parser.add_argument("--state-file", default="/var/lib/rf983/network-egress-state.json")
    parser.add_argument("--sys-class-net", default="/sys/class/net", help=argparse.SUPPRESS)
    parser.add_argument("--monthly-budget-gb", type=float)
    parser.add_argument("--warning-threshold-percent", type=float, default=80.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        previous = load_state(args.state_file)
        counter = read_tx_bytes(args.interface, args.sys_class_net)
        report, next_state = build_egress_report(
            interface=args.interface, tx_bytes=counter, sampled_at=time.time(),
            previous_state=previous, monthly_budget_gb=args.monthly_budget_gb,
            warning_threshold_percent=args.warning_threshold_percent,
        )
        save_state(args.state_file, next_state)
    except (OSError, ValueError) as exc:
        print(f"RF983 egress monitor failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"Interface: {report['interface']} | status: {report['status']}")
        print(f"Average egress: {report['interval']['average_egress_kbps']} kbps")
        print(f"30-day projection: {report['projection']['thirty_day_egress_gb']} GB")
        if report["projection"]["budget_warning"]:
            print("WARNING: projected egress has reached the configured budget warning threshold")
        print(report["scope"])
    return 1 if report["projection"]["budget_warning"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
