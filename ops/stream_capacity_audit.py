#!/usr/bin/env python3
"""Read-only RF983 listener egress capacity and safety-margin audit."""
from __future__ import annotations
import argparse
import json
import math
import sys

def audit_stream_capacity(*, stream_bitrate_kbps: int = 128, target_listeners: int = 25,
                          usable_uplink_kbps: int | float | None = None,
                          protocol_overhead_percent: float = 5.0,
                          reserve_percent: float = 20.0) -> dict:
    """Estimate safe listeners using explicitly supplied usable uplink capacity."""
    if isinstance(stream_bitrate_kbps, bool) or not isinstance(stream_bitrate_kbps, int) or stream_bitrate_kbps <= 0:
        raise ValueError("stream_bitrate_kbps must be a positive integer")
    if isinstance(target_listeners, bool) or not isinstance(target_listeners, int) or target_listeners < 1:
        raise ValueError("target_listeners must be a positive integer")
    if usable_uplink_kbps is not None:
        if isinstance(usable_uplink_kbps, bool) or not isinstance(usable_uplink_kbps, (int, float)):
            raise ValueError("usable_uplink_kbps must be a positive finite number")
        if not math.isfinite(usable_uplink_kbps) or usable_uplink_kbps <= 0:
            raise ValueError("usable_uplink_kbps must be a positive finite number")
    for name, value in (("protocol_overhead_percent", protocol_overhead_percent),
                        ("reserve_percent", reserve_percent)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number")
        if not 0 <= value < 100:
            raise ValueError(f"{name} must be >= 0 and < 100")
    per_listener = stream_bitrate_kbps * (1 + protocol_overhead_percent / 100)
    safe_uplink = None if usable_uplink_kbps is None else usable_uplink_kbps * (1 - reserve_percent / 100)
    maximum = None if safe_uplink is None else math.floor(safe_uplink / per_listener)
    configured = safe_uplink is not None
    checks = [
        {"name": "usable_uplink_capacity_configured", "ok": configured,
         "detail": "measured usable uplink capacity supplied" if configured else
                   "no measured usable uplink capacity supplied; capacity cannot be certified"},
        {"name": "target_listener_capacity", "ok": bool(configured and maximum >= target_listeners),
         "detail": (f"safe estimated capacity: {maximum} listener(s); target: {target_listeners}"
                    if configured else "target capacity is indeterminate until usable uplink is measured")},
    ]
    return {
        "schema_version": 1, "ready": all(check["ok"] for check in checks),
        "inputs": {"stream_bitrate_kbps": stream_bitrate_kbps, "target_listeners": target_listeners,
                   "usable_uplink_kbps": usable_uplink_kbps,
                   "protocol_overhead_percent": protocol_overhead_percent, "reserve_percent": reserve_percent},
        "estimate": {"estimated_egress_per_listener_kbps": round(per_listener, 3),
                     "reserved_uplink_kbps": None if safe_uplink is None else round(safe_uplink, 3),
                     "maximum_safe_listeners": maximum,
                     "target_egress_kbps": round(per_listener * target_listeners, 3),
                     "estimated_target_utilization_percent": None if safe_uplink is None else
                         round((per_listener * target_listeners / safe_uplink) * 100, 2)},
        "checks": checks,
        "scope": ("planning estimate only; depends on a manually supplied sustained usable uplink value; "
                  "does not measure bandwidth, test concurrent listeners, account for hosting-provider "
                  "traffic quotas, or certify public reachability, decoded audio or uptime"),
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream-bitrate-kbps", type=int, default=128)
    parser.add_argument("--target-listeners", type=int, default=25)
    parser.add_argument("--usable-uplink-kbps", type=float,
                        help="measured sustained usable outbound capacity, not nominal link speed")
    parser.add_argument("--protocol-overhead-percent", type=float, default=5.0)
    parser.add_argument("--reserve-percent", type=float, default=20.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = audit_stream_capacity(stream_bitrate_kbps=args.stream_bitrate_kbps,
            target_listeners=args.target_listeners, usable_uplink_kbps=args.usable_uplink_kbps,
            protocol_overhead_percent=args.protocol_overhead_percent, reserve_percent=args.reserve_percent)
    except ValueError as exc:
        print(f"RF983 stream capacity audit failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for check in report["checks"]:
            print(f"[{'PASS' if check['ok'] else 'BLOCKED'}] {check['name']}: {check['detail']}")
        print("Estimate: " + json.dumps(report["estimate"], sort_keys=True))
        print(report["scope"])
    return 0 if report["ready"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
