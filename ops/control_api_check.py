#!/usr/bin/env python3
"""Check the RF983 control API health contract without third-party packages."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", default="http://127.0.0.1:8783/health",
        help="Health endpoint URL (default: localhost control API)",
    )
    parser.add_argument(
        "--require-audio", action="store_true",
        help="Fail unless the API reports audio_pipeline=connected",
    )
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()

    request = urllib.request.Request(
        args.url, headers={"Accept": "application/json",
                           "User-Agent": "RF983-Control-HealthCheck/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            if response.status != 200:
                raise ValueError(f"unexpected HTTP status {response.status}")
            payload = json.loads(response.read(65536).decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise ValueError("health response is not an ok JSON object")
        if payload.get("service") != "rf983-broadcast-control":
            raise ValueError("unexpected service identity")
        audio_state = payload.get("audio_pipeline", "unknown")
        if args.require_audio and audio_state != "connected":
            raise ValueError(f"audio pipeline is not connected (state={audio_state})")
        print(f"OK: control API healthy; audio_pipeline={audio_state}")
        return 0
    except (urllib.error.URLError, TimeoutError, OSError, ValueError,
            UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
