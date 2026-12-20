#!/usr/bin/env python3
"""Check RF983 deployment prerequisites without exposing configured secrets."""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import urlparse


def run_preflight(require_stream: bool = False) -> dict:
    checks = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    python_ok = __import__("sys").version_info >= (3, 10)
    add("python", "pass" if python_ok else "fail",
        f"Python {__import__('sys').version.split()[0]} (3.10+ required)")

    for binary in ("ffmpeg", "ffprobe"):
        found = shutil.which(binary)
        add(binary, "pass" if found else "fail",
            f"available at {found}" if found else f"{binary} not found on PATH")

    data_dir = Path(os.environ.get("RF983_DATA_DIR", "engine/data"))
    media_root = Path(os.environ.get("RF983_MEDIA_ROOT", "engine/media"))
    database = Path(os.environ.get("RF983_AUTOMATION_DB", str(data_dir / "automation.sqlite3")))

    for name, directory in (("data_directory", data_dir), ("media_directory", media_root)):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix=".rf983-write-test-", dir=directory, delete=True):
                pass
            add(name, "pass", f"exists and writable: {directory}")
        except OSError as exc:
            add(name, "fail", f"not writable: {type(exc).__name__}")

    try:
        database.parent.mkdir(parents=True, exist_ok=True)
        if database.exists():
            with sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True, timeout=5) as db:
                integrity = db.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError("SQLite quick_check did not return ok")
            add("automation_database", "pass", "SQLite quick_check: ok")
        else:
            add("automation_database", "warning", "not created yet; it will be initialized by the automation service")
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        add("automation_database", "fail", f"database check failed: {type(exc).__name__}")

    token = os.environ.get("RF983_OPERATOR_TOKEN", "")
    token_ok = len(token) >= 32
    add("operator_token", "pass" if token_ok else "fail",
        "configured with at least 32 characters" if token_ok else "missing or shorter than 32 characters")

    host = os.environ.get("RF983_HOST", "127.0.0.1")
    local_hosts = {"127.0.0.1", "::1", "localhost"}
    add("api_bind_address", "pass" if host in local_hosts else "warning",
        "loopback-only bind" if host in local_hosts else "non-loopback bind; do not expose without TLS and a security review")

    source = os.environ.get("RF983_ICECAST_SOURCE_URL", "")
    parsed = urlparse(source) if source else None
    source_ok = bool(parsed and parsed.scheme in {"http", "https", "icecast"} and parsed.netloc)
    if source_ok:
        add("stream_source", "pass", "source URL configured (value intentionally hidden)")
    else:
        add("stream_source", "fail" if require_stream else "warning",
            "RF983_ICECAST_SOURCE_URL is not configured" if not source else "source URL must use http, https or icecast scheme")

    failures = sum(x["status"] == "fail" for x in checks)
    warnings = sum(x["status"] == "warning" for x in checks)
    return {"ready": failures == 0 and (not require_stream or source_ok),
            "failures": failures, "warnings": warnings, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-stream", action="store_true",
                        help="treat a missing/invalid RF983_ICECAST_SOURCE_URL as a failure")
    args = parser.parse_args()
    report = run_preflight(args.require_stream)
    for check in report["checks"]:
        print(f"[{check['status'].upper():7}] {check['name']}: {check['detail']}")
    print(f"Summary: {report['failures']} failure(s), {report['warnings']} warning(s)")
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
