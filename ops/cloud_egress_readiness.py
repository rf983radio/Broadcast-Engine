#!/usr/bin/env python3
"""Combine local interface egress evidence with RF983 listener-capacity planning."""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

from stream_capacity_audit import audit_stream_capacity

_INTERFACE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


def read_sample_state(path: str | Path, interface: str) -> dict | None:
    """Read the versioned state written by network_egress_monitor.py."""
    if interface in {".", ".."} or not _INTERFACE.fullmatch(interface):
        raise ValueError("interface must be a valid Linux interface name")
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        state = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"egress state is not valid JSON: {exc}") from exc
    if not isinstance(state, dict) or state.get("schema_version") != 1:
        raise ValueError("egress state must be a schema-version-1 object")
    if state.get("interface") != interface:
        raise ValueError("egress state interface does not match requested interface")
    count, timestamp = state.get("tx_bytes"), state.get("sampled_at")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("egress state tx_bytes is invalid")
    if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
            or not math.isfinite(timestamp) or timestamp <= 0):
        raise ValueError("egress state sampled_at is invalid")
    return state


def build_cloud_egress_readiness_report(
    *, interface: str, tx_bytes: int, sampled_at: float,
    previous_state: dict | None, usable_uplink_kbps: float,
    stream_bitrate_kbps: int = 128, target_listeners: int = 25,
    protocol_overhead_percent: float = 5.0, reserve_percent: float = 20.0,
    max_sample_interval_seconds: int = 900,
) -> dict:
    """Build a fail-closed report from two local counter samples and measured uplink."""
    if interface in {".", ".."} or not isinstance(interface, str) or not _INTERFACE.fullmatch(interface):
        raise ValueError("interface must be a valid Linux interface name")
    if isinstance(tx_bytes, bool) or not isinstance(tx_bytes, int) or tx_bytes < 0:
        raise ValueError("tx_bytes must be a non-negative integer")
    if (isinstance(sampled_at, bool) or not isinstance(sampled_at, (int, float))
            or not math.isfinite(sampled_at) or sampled_at <= 0):
        raise ValueError("sampled_at must be a positive finite timestamp")
    if (isinstance(max_sample_interval_seconds, bool)
            or not isinstance(max_sample_interval_seconds, int)
            or max_sample_interval_seconds <= 0):
        raise ValueError("max_sample_interval_seconds must be a positive integer")

    status = "baseline"
    elapsed = delta = rate_kbps = None
    if previous_state is not None:
        if not isinstance(previous_state, dict) or previous_state.get("schema_version") != 1:
            raise ValueError("egress state must be a schema-version-1 object")
        if previous_state.get("interface") != interface:
            raise ValueError("egress state interface does not match requested interface")
        old_bytes, old_time = previous_state.get("tx_bytes"), previous_state.get("sampled_at")
        if isinstance(old_bytes, bool) or not isinstance(old_bytes, int) or old_bytes < 0:
            raise ValueError("egress state tx_bytes is invalid")
        if (isinstance(old_time, bool) or not isinstance(old_time, (int, float))
                or not math.isfinite(old_time) or old_time <= 0):
            raise ValueError("egress state sampled_at is invalid")
        elapsed = sampled_at - old_time
        if elapsed <= 0:
            raise ValueError("sample timestamp must be later than previous sample")
        if tx_bytes < old_bytes:
            status, elapsed = "counter_reset", None
        else:
            status = "measured"
            delta = tx_bytes - old_bytes
            rate_kbps = delta / elapsed * 8 / 1000

    fresh = status == "measured" and elapsed is not None and elapsed <= max_sample_interval_seconds
    capacity = audit_stream_capacity(
        stream_bitrate_kbps=stream_bitrate_kbps,
        target_listeners=target_listeners,
        usable_uplink_kbps=usable_uplink_kbps,
        protocol_overhead_percent=protocol_overhead_percent,
        reserve_percent=reserve_percent,
    )
    checks = [{
        "name": "recent_egress_measurement",
        "ok": fresh,
        "detail": (
            f"two-sample interface measurement covers {elapsed:.3f} seconds"
            if fresh else
            "a valid recent two-sample measurement is required; take a new baseline and sample again if needed"
        ),
    }]
    checks.extend(capacity["checks"])
    return {
        "schema_version": 1,
        "ready": all(item["ok"] for item in checks),
        "interface_egress": {
            "interface": interface, "status": status,
            "interval": {
                "elapsed_seconds": None if elapsed is None else round(elapsed, 3),
                "transmitted_bytes": delta,
                "average_egress_kbps": None if rate_kbps is None else round(rate_kbps, 3),
            },
        },
        "listener_capacity": capacity,
        "checks": checks,
        "scope": (
            "local combined evidence only; interface egress includes all traffic and is not isolated RF983 audio; "
            "usable uplink is an operator-supplied sustained measurement; capacity remains an estimate, "
            "not a concurrent-listener test, provider quota/billing check, public audio decode or uptime proof"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--state-file", default="/var/lib/rf983/network-egress-state.json")
    parser.add_argument("--sys-class-net", default="/sys/class/net", help=argparse.SUPPRESS)
    parser.add_argument("--usable-uplink-kbps", type=float, required=True,
                        help="operator-measured sustained usable outbound capacity")
    parser.add_argument("--stream-bitrate-kbps", type=int, default=128)
    parser.add_argument("--target-listeners", type=int, default=25)
    parser.add_argument("--protocol-overhead-percent", type=float, default=5.0)
    parser.add_argument("--reserve-percent", type=float, default=20.0)
    parser.add_argument("--max-sample-interval-seconds", type=int, default=900)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        state = read_sample_state(args.state_file, args.interface)
        counter_path = Path(args.sys_class_net) / args.interface / "statistics" / "tx_bytes"
        counter = int(counter_path.read_text(encoding="ascii").strip())
        report = build_cloud_egress_readiness_report(
            interface=args.interface, tx_bytes=counter, sampled_at=time.time(),
            previous_state=state, usable_uplink_kbps=args.usable_uplink_kbps,
            stream_bitrate_kbps=args.stream_bitrate_kbps,
            target_listeners=args.target_listeners,
            protocol_overhead_percent=args.protocol_overhead_percent,
            reserve_percent=args.reserve_percent,
            max_sample_interval_seconds=args.max_sample_interval_seconds,
        )
    except (OSError, ValueError) as exc:
        print(f"RF983 Cloud egress readiness failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for check in report["checks"]:
            print(f"[{'PASS' if check['ok'] else 'BLOCKED'}] {check['name']}: {check['detail']}")
        print("Egress sample: " + json.dumps(report["interface_egress"]["interval"], sort_keys=True))
        print("Listener estimate: " + json.dumps(report["listener_capacity"]["estimate"], sort_keys=True))
        print(report["scope"])
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
