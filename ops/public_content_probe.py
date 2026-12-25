#!/usr/bin/env python3
"""Probe the public schedule and Malayalam-news feeds over verified HTTPS.

The probe is read-only, bounded, does not follow redirects, sends no credentials,
and reports schema failures without echoing URLs or feed content.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import ssl
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener
from typing import Callable

_MAX_BODY = 256 * 1024


class _DuplicateJSONKeyError(ValueError):
    """Raised when a public API document repeats an object key."""


def _reject_duplicate_json_keys(pairs):
    """Reject ambiguous fields in every JSON object, including nested feed items."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKeyError("public content JSON contains a duplicate object key")
        result[key] = value
    return result
_NEWS_TIMEZONE = ZoneInfo("Asia/Kolkata")
_NEWS_INTERVAL = timedelta(minutes=30)
_NEWS_DURATION_SECONDS = 600
_ALLOWED_ITEM_FIELDS = {"id", "kind", "title", "start_at", "end_at", "timezone", "language"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _valid_base_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").rstrip(".").lower()
        if not (
            parsed.scheme == "https" and bool(host)
            and parsed.username is None and parsed.password is None
            and parsed.port in (None, 443) and parsed.path in ("", "/")
            and not parsed.query and not parsed.fragment
        ):
            return False
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return len(host.split(".")) >= 2
    except (TypeError, ValueError):
        return False


def _aware_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed
    except (TypeError, ValueError, OverflowError):
        return None



def _expected_news_slots(requested_start: datetime, requested_end: datetime) -> set[str]:
    """Return every station-local half-hour news start inside the requested window."""
    if (requested_start.tzinfo is None or requested_start.utcoffset() is None
            or requested_end.tzinfo is None or requested_end.utcoffset() is None):
        raise ValueError("news cadence window must use timezone-aware timestamps")
    if requested_end <= requested_start:
        raise ValueError("news cadence window end must be after its start")
    local_start = requested_start.astimezone(_NEWS_TIMEZONE)
    end = requested_end.astimezone(_NEWS_TIMEZONE)
    cursor = local_start.replace(second=0, microsecond=0)
    if cursor.minute not in (0, 30) or cursor != local_start:
        if cursor.minute < 30:
            cursor = cursor.replace(minute=30)
        else:
            cursor = cursor.replace(minute=0) + timedelta(hours=1)
    slots: set[str] = set()
    while cursor < end:
        slots.add(cursor.astimezone(timezone.utc).isoformat())
        cursor += _NEWS_INTERVAL
    return slots

def _validate_feed(payload: object, expected_kind: str,
                   requested_start: datetime | None = None,
                   requested_end: datetime | None = None) -> tuple[bool, str]:
    if not isinstance(payload, dict) or set(payload) != {"items", "range"}:
        return False, "public feed must contain only items and range fields"
    items, date_range = payload.get("items"), payload.get("range")
    if not isinstance(items, list) or len(items) > 500:
        return False, "public feed items must be an array of at most 500 entries"
    if not isinstance(date_range, dict) or set(date_range) != {"from", "to"}:
        return False, "public feed range has an invalid schema"
    start, end = _aware_timestamp(date_range.get("from")), _aware_timestamp(date_range.get("to"))
    if start is None or end is None or end <= start:
        return False, "public feed range must contain ordered timezone-aware timestamps"
    if requested_start is not None and start > requested_start:
        return False, "public feed range starts after the requested seven-day window"
    if requested_end is not None and end < requested_end:
        return False, "public feed range ends before the requested seven-day window"

    seen_occurrences: set[tuple[str, str]] = set()
    observed_news_slots: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) - _ALLOWED_ITEM_FIELDS:
            return False, "public feed item contains an invalid schema or private fields"
        required = {"id", "kind", "title", "start_at", "end_at", "timezone"}
        if not required.issubset(item):
            return False, "public feed item is missing required fields"
        item_id, title = item["id"], item["title"]
        if not isinstance(item_id, str) or not item_id.strip() or len(item_id) > 128:
            return False, "public feed item identifier is invalid"
        if item["kind"] != expected_kind:
            return False, "public feed item kind does not match its endpoint"
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            return False, "public feed item title is invalid"
        item_start = _aware_timestamp(item["start_at"])
        item_end = _aware_timestamp(item["end_at"])
        if item_start is None or item_end is None or item_end <= item_start:
            return False, "public feed item timestamps must be ordered and timezone-aware"
        occurrence_key = (item_id, item_start.astimezone(timezone.utc).isoformat())
        if occurrence_key in seen_occurrences:
            return False, "public feed contains a duplicate scheduled occurrence"
        seen_occurrences.add(occurrence_key)
        zone = item["timezone"]
        if not isinstance(zone, str) or not zone.strip() or len(zone) > 64:
            return False, "public feed item timezone is invalid"
        try:
            item_zone = ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            return False, "public feed item timezone is not a valid IANA zone"
        if (item_start.astimezone(item_zone).utcoffset() != item_start.utcoffset()
                or item_end.astimezone(item_zone).utcoffset() != item_end.utcoffset()):
            return False, "public feed timestamp offsets do not match the declared IANA timezone"
        if item_end <= start or item_start >= end:
            return False, "public feed item does not overlap the declared feed range"
        if requested_start is not None and item_end <= requested_start:
            return False, "public feed item ends before the requested seven-day window"
        if requested_end is not None and item_start >= requested_end:
            return False, "public feed item starts after the requested seven-day window"
        if expected_kind == "news":
            if item.get("language") != "ml":
                return False, "public news feed contains a non-Malayalam item"
            if zone != "Asia/Kolkata":
                return False, "public news feed must use the station timezone Asia/Kolkata"
            local_start = item_start.astimezone(_NEWS_TIMEZONE)
            if (local_start.minute not in (0, 30) or local_start.second != 0
                    or local_start.microsecond != 0):
                return False, "public Malayalam news must start on a station-local half-hour boundary"
            duration = (item_end.astimezone(timezone.utc) - item_start.astimezone(timezone.utc)).total_seconds()
            if duration != _NEWS_DURATION_SECONDS:
                return False, "public Malayalam news bulletins must be exactly 600 seconds"
            slot_key = item_start.astimezone(timezone.utc).isoformat()
            if slot_key in observed_news_slots:
                return False, "public Malayalam news feed contains more than one bulletin for a half-hour slot"
            observed_news_slots.add(slot_key)
        if expected_kind == "programme" and "language" in item:
            return False, "public programme feed contains an unexpected language field"
    if expected_kind == "news" and requested_start is not None and requested_end is not None:
        missing_slots = _expected_news_slots(requested_start, requested_end) - observed_news_slots
        if missing_slots:
            return False, "public Malayalam news feed is missing one or more expected 30-minute bulletin slots"
    return True, "public feed matches its documented read-only contract"


def _validate_cross_feed_intervals(programmes: list[dict], news: list[dict]) -> tuple[bool, str]:
    """Reject any public programme interval that overlaps a Malayalam bulletin."""
    try:
        programme_intervals = []
        for item in programmes:
            start, end = _aware_timestamp(item.get("start_at")), _aware_timestamp(item.get("end_at"))
            if start is None or end is None or end <= start:
                return False, "public programme feed contains an invalid interval"
            programme_intervals.append((start.astimezone(timezone.utc), end.astimezone(timezone.utc)))
        for item in news:
            start, end = _aware_timestamp(item.get("start_at")), _aware_timestamp(item.get("end_at"))
            if start is None or end is None or end <= start:
                return False, "public Malayalam news feed contains an invalid interval"
            news_start, news_end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
            for programme_start, programme_end in programme_intervals:
                if programme_start < news_end and news_start < programme_end:
                    return False, "a public programme overlaps a Malayalam news bulletin"
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False, "public schedule/news interval comparison failed closed"
    return True, "public programme and Malayalam news intervals do not overlap"


def probe_public_content(
    api_base_url: str,
    *,
    opener_factory: Callable | None = None,
    timeout: float = 10.0,
    now: datetime | None = None,
) -> dict:
    """Probe both public content endpoints for a rolling seven-day window."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if not isinstance(api_base_url, str) or not _valid_base_url(api_base_url.strip()):
        add("public_content_api_url", False,
            "public API base URL must be an origin-only HTTPS URL on port 443")
        return _report(checks)

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        add("public_content_probe_clock", False, "probe clock must be timezone-aware")
        return _report(checks)
    start = current.astimezone(timezone.utc)
    end = start + timedelta(days=7)
    query = urlencode({"from": start.isoformat(), "to": end.isoformat()})
    try:
        opener = (build_opener(_NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
                  if opener_factory is None else opener_factory())
    except Exception:
        add("public_content_transport", False, "public content probe could not initialise HTTPS")
        return _report(checks)

    accepted_feeds: dict[str, list[dict]] = {}
    for endpoint, expected_kind in (("/api/public/schedule", "programme"),
                                    ("/api/public/news", "news")):
        request = Request(api_base_url.strip().rstrip("/") + endpoint + "?" + query, headers={
            "Accept": "application/json",
            "User-Agent": "RF983-Launch-Acceptance/1",
            "Cache-Control": "no-cache",
        }, method="GET")
        prefix = "public_schedule" if expected_kind == "programme" else "public_malayalam_news"
        try:
            with opener.open(request, timeout=timeout) as response:
                status = getattr(response, "status", response.getcode())
                if status != 200:
                    add(prefix + "_http_status", False, "public content endpoint did not return HTTP 200")
                    continue
                add(prefix + "_http_status", True, "public content endpoint returned HTTP 200")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type != "application/json":
                    add(prefix + "_content_type", False, "public content endpoint did not return application/json")
                    continue
                add(prefix + "_content_type", True, "public content endpoint returned application/json")
                body = response.read(_MAX_BODY + 1)
                if len(body) > _MAX_BODY:
                    add(prefix + "_response_size", False, "public content response exceeded the 256 KiB safety limit")
                    continue
                try:
                    payload = json.loads(
                        body.decode("utf-8"),
                        object_pairs_hook=_reject_duplicate_json_keys,
                    )
                except _DuplicateJSONKeyError:
                    add(prefix + "_json", False, "public content endpoint returned ambiguous duplicate JSON fields")
                    continue
                except (UnicodeDecodeError, json.JSONDecodeError):
                    add(prefix + "_json", False, "public content endpoint did not return valid UTF-8 JSON")
                    continue
                valid, detail = _validate_feed(payload, expected_kind, start, end)
                add(prefix + "_contract", valid, detail)
                if valid:
                    accepted_feeds[expected_kind] = payload["items"]
        except HTTPError:
            add(prefix + "_http_status", False, "public content endpoint returned a non-success HTTP response")
        except (URLError, TimeoutError, OSError, ValueError):
            add(prefix + "_reachable", False, "public content endpoint could not be reached over verified HTTPS")
        except Exception:
            add(prefix + "_reachable", False, "public content probe failed unexpectedly")
    if "programme" in accepted_feeds and "news" in accepted_feeds:
        valid, detail = _validate_cross_feed_intervals(
            accepted_feeds["programme"], accepted_feeds["news"]
        )
        add("public_schedule_news_overlap", valid, detail)
    else:
        add("public_schedule_news_overlap", False,
            "both public feeds must pass their individual contracts before cross-feed acceptance")
    return _report(checks)


def _report(checks: list[dict]) -> dict:
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "decision": "GO" if failed == 0 else "NO_GO",
        "ok": failed == 0,
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "scope": "read-only HTTPS contract probes of public schedule and Malayalam-news feeds; not editorial or rights approval",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base-url", required=True, help="origin-only public HTTPS API base URL")
    parser.add_argument("--json", action="store_true", help="print a redacted JSON report")
    args = parser.parse_args()
    report = probe_public_content(args.api_base_url)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("RF983 PUBLIC CONTENT: " + report["decision"])
        for check in report["checks"]:
            print(("[PASS] " if check["ok"] else "[FAIL] ") + check["name"] + ": " + check["detail"])
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
