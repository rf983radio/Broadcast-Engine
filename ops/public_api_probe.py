#!/usr/bin/env python3
"""Probe RF983's public, read-only live-status API without exposing response data.

The probe performs one bounded HTTPS GET to /api/live. It does not follow
redirects, send credentials, mutate state, or print endpoint/response values.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
import ssl
import sys
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

_MAX_BODY = 64 * 1024
_MAX_HEARTBEAT_AGE_SECONDS = 120
_MAX_FUTURE_CLOCK_SKEW_SECONDS = 30
_ALLOWED_FIELDS = {
    "status", "title", "kind", "item_id", "updated_at", "stale",
    "listener_status", "listener_verified", "listener_checked_at",
}
_LISTENER_STATES = {
    "healthy", "starting", "degraded", "offline", "recovering",
    "stopped", "stale", "unknown",
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _valid_base_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
        )
    except (TypeError, ValueError):
        return False


def _parse_iso8601_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _is_iso8601_timestamp(value: str) -> bool:
    return _parse_iso8601_timestamp(value) is not None


def _timestamp_is_fresh(value: str, now: datetime) -> bool:
    """Require a heartbeat within 120 seconds, allowing 30 seconds of clock skew."""
    parsed = _parse_iso8601_timestamp(value)
    if parsed is None or now.tzinfo is None or now.utcoffset() is None:
        return False
    age = (now.astimezone(timezone.utc) - parsed).total_seconds()
    return -_MAX_FUTURE_CLOCK_SKEW_SECONDS <= age <= _MAX_HEARTBEAT_AGE_SECONDS


def _validate_payload(payload: object) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "public live API response must be a JSON object"
    unexpected = set(payload) - _ALLOWED_FIELDS
    if unexpected:
        return False, "public live API response contains fields outside the documented public allowlist"
    required = {"status", "updated_at", "stale", "listener_status", "listener_verified", "listener_checked_at"}
    missing = required - set(payload)
    if missing:
        return False, "public live API response is missing required contract fields"
    if not isinstance(payload["status"], str) or not payload["status"].strip():
        return False, "public live API status must be a non-empty string"
    if payload["updated_at"] is not None and (
            not isinstance(payload["updated_at"], str)
            or not _is_iso8601_timestamp(payload["updated_at"])
    ):
        return False, "public live API update timestamp must be ISO-8601 with an explicit timezone or null"
    if not isinstance(payload["stale"], bool):
        return False, "public live API stale flag must be boolean"
    if payload["listener_status"] not in _LISTENER_STATES:
        return False, "public live API listener status is not recognised"
    if not isinstance(payload["listener_verified"], bool):
        return False, "public live API listener verification flag must be boolean"
    if payload["listener_verified"] != (payload["listener_status"] == "healthy"):
        return False, "public live API listener verification flag contradicts listener status"
    if payload["listener_checked_at"] is not None and (
            not isinstance(payload["listener_checked_at"], str)
            or not _is_iso8601_timestamp(payload["listener_checked_at"])
    ):
        return False, "public live API listener timestamp must be ISO-8601 with an explicit timezone or null"
    for key in ("title", "kind"):
        if key in payload and payload[key] is not None and not isinstance(payload[key], str):
            return False, "public live API content metadata has an invalid type"
    if "item_id" in payload and payload["item_id"] is not None and not isinstance(payload["item_id"], (str, int)):
        return False, "public live API item identifier has an invalid type"
    return True, "public live API response matches the documented read-only contract"


def probe_public_api(
    api_base_url: str,
    *,
    opener_factory: Callable | None = None,
    timeout: float = 10.0,
    clock: Callable[[], datetime] | None = None,
) -> dict:
    """Return a redacted PASS/FAIL report for the public /api/live endpoint."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if not isinstance(api_base_url, str) or not _valid_base_url(api_base_url.strip()):
        add("public_api_url", False, "public API base URL must be an origin-only HTTPS URL on port 443")
        return _report(checks)

    endpoint = api_base_url.strip().rstrip("/") + "/api/live"
    request = Request(endpoint, headers={
        "Accept": "application/json",
        "User-Agent": "RF983-Launch-Acceptance/1",
        "Cache-Control": "no-cache",
    }, method="GET")
    try:
        if opener_factory is None:
            opener = build_opener(_NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
        else:
            opener = opener_factory()
        with opener.open(request, timeout=timeout) as response:
            status = getattr(response, "status", response.getcode())
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if status != 200:
                add("public_api_http_status", False, "public live API did not return HTTP 200")
                return _report(checks)
            add("public_api_http_status", True, "public live API returned HTTP 200")
            if content_type != "application/json":
                add("public_api_content_type", False, "public live API did not return application/json")
                return _report(checks)
            add("public_api_content_type", True, "public live API returned application/json")
            body = response.read(_MAX_BODY + 1)
            if len(body) > _MAX_BODY:
                add("public_api_response_size", False, "public live API response exceeded the 64 KiB safety limit")
                return _report(checks)
            add("public_api_response_size", True, "public live API response was within the 64 KiB safety limit")
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                add("public_api_json", False, "public live API response was not valid UTF-8 JSON")
                return _report(checks)
            valid, detail = _validate_payload(payload)
            add("public_api_contract", valid, detail)
            if valid:
                now = (clock or (lambda: datetime.now(timezone.utc)))()
                playout_fresh = (
                    isinstance(payload["updated_at"], str)
                    and _timestamp_is_fresh(payload["updated_at"], now)
                )
                listener_fresh = (
                    isinstance(payload["listener_checked_at"], str)
                    and _timestamp_is_fresh(payload["listener_checked_at"], now)
                )
                heartbeat_fresh = playout_fresh and listener_fresh
                add(
                    "public_api_heartbeat_freshness",
                    heartbeat_fresh,
                    "playout and listener heartbeats are both within 120 seconds"
                    if heartbeat_fresh else
                    "playout and listener heartbeats must both be no older than 120 seconds and no more than 30 seconds in the future",
                )
                on_air = (
                    payload["status"] == "playing"
                    and payload["stale"] is False
                    and heartbeat_fresh
                    and payload["listener_status"] == "healthy"
                    and payload["listener_verified"] is True
                )
                add(
                    "public_api_on_air_state",
                    on_air,
                    "fresh playout heartbeat and independently decoded public listener are both healthy"
                    if on_air else
                    "launch requires playing, non-stale playout with fresh timestamps and a verified healthy public listener",
                )
    except HTTPError as exc:
        # Do not print exception text: it can contain the full endpoint URL.
        add("public_api_http_status", False,
            "public live API returned a non-success HTTP response" if exc.code else "public live API request failed")
    except (URLError, TimeoutError, OSError, ValueError):
        add("public_api_reachable", False, "public live API could not be reached over verified HTTPS")
    except Exception:
        # Keep unexpected transport/library failures redacted and fail closed.
        add("public_api_reachable", False, "public live API probe failed unexpectedly")
    return _report(checks)


def _report(checks: list[dict]) -> dict:
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "decision": "GO" if failed == 0 else "NO_GO",
        "ok": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": "single read-only HTTPS GET of /api/live; not a full API, authentication, load or uptime certification",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base-url", required=True, help="origin-only public HTTPS API base URL")
    parser.add_argument("--json", action="store_true", help="print a redacted JSON report")
    args = parser.parse_args()
    report = probe_public_api(args.api_base_url)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("RF983 PUBLIC API: " + report["decision"])
        for check in report["checks"]:
            print(("[PASS] " if check["ok"] else "[FAIL] ") + check["name"] + ": " + check["detail"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
