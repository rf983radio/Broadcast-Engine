#!/usr/bin/env python3
"""Read-only Cloudflare inventory gate for RF983 infrastructure.

Requires a narrowly scoped API token with Workers Scripts Read, Workers R2 Storage Metadata Read,
Pages Metadata Read, Zone Zone Read and Account Settings Read permissions. It never creates, updates, deletes or deploys resources.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

API_ROOT = "https://api.cloudflare.com/client/v4"
ACCOUNT_ID = re.compile(r"^[0-9a-fA-F]{32}$")
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_PAGES = 100


class CloudflareAPIError(RuntimeError):
    """A safe, non-secret Cloudflare API failure."""

    def __init__(self, status: int, codes: tuple[int, ...] = ()):
        self.status = status
        self.codes = codes
        super().__init__(f"Cloudflare API request failed (HTTP {status}, codes {codes}).")


def _error_codes(payload: object) -> tuple[int, ...]:
    """Extract only well-formed integer API codes from an untrusted response."""
    if not isinstance(payload, dict):
        return ()
    errors = payload.get("errors", [])
    if not isinstance(errors, list):
        return ()
    return tuple(
        item["code"] for item in errors
        if isinstance(item, dict) and type(item.get("code")) is int
    )


class _NoRedirect(HTTPRedirectHandler):
    """Never forward an API bearer token through an HTTP redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request_json(path: str, token: str, timeout: float = 8.0) -> dict:
    if not path.startswith("/"):
        raise ValueError("API path must be absolute.")
    request = Request(
        API_ROOT + path,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "RF983-Cloudflare-ReadOnly-Preflight/1",
        },
        method="GET",
    )
    opener = build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                raise CloudflareAPIError(response.status)
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        codes = ()
        try:
            payload = json.loads(exc.read(MAX_RESPONSE_BYTES).decode("utf-8"))
            codes = _error_codes(payload)
        except (ValueError, UnicodeError, TypeError):
            pass
        raise CloudflareAPIError(exc.code, codes) from None
    except (URLError, TimeoutError, OSError):
        raise CloudflareAPIError(0) from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise CloudflareAPIError(200)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise CloudflareAPIError(200) from None
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise CloudflareAPIError(200, _error_codes(payload))
    return payload


def _all_results(
    path: str,
    token: str,
    get_json: Callable = _request_json,
    *,
    pagination: str = "page",
    per_page: int = 50,
) -> list:
    """Collect one Cloudflare list endpoint using its documented pagination model."""
    if pagination not in {"none", "page", "cursor"} or not 1 <= per_page <= 1000:
        raise ValueError("Unsupported Cloudflare pagination configuration.")
    results = []
    cursor = None
    seen_cursors = set()
    for page in range(1, MAX_PAGES + 1):
        if pagination == "none":
            params = {}
        elif pagination == "cursor":
            params = {"per_page": per_page}
            if cursor:
                params["cursor"] = cursor
        else:
            params = {"per_page": per_page, "page": page}
        separator = "&" if "?" in path else "?"
        request_path = f"{path}{separator}{urlencode(params)}" if params else path
        payload = get_json(request_path, token)
        if not isinstance(payload, dict):
            raise CloudflareAPIError(200)
        batch = payload.get("result")
        if pagination == "cursor":
            # R2 returns buckets in result and its continuation cursor in result_info.cursor.
            if not isinstance(batch, dict):
                raise CloudflareAPIError(200)
            buckets = batch.get("buckets")
            info = payload.get("result_info")
            if not isinstance(buckets, list) or not isinstance(info, dict):
                raise CloudflareAPIError(200)
            next_cursor = info.get("cursor")
            if next_cursor is not None and not isinstance(next_cursor, str):
                raise CloudflareAPIError(200)
            results.extend(buckets)
            if next_cursor:
                if next_cursor in seen_cursors:
                    raise CloudflareAPIError(200)
                seen_cursors.add(next_cursor)
                cursor = next_cursor
                continue
            break
        if not isinstance(batch, list):
            raise CloudflareAPIError(200)
        results.extend(batch)
        if pagination == "none":
            break
        info = payload.get("result_info")
        if info is None:
            if len(batch) < per_page:
                break
            continue
        if not isinstance(info, dict):
            raise CloudflareAPIError(200)
        total_pages = info.get("total_pages")
        if type(total_pages) is not int or total_pages < 0 or total_pages > MAX_PAGES:
            raise CloudflareAPIError(200)
        if total_pages == 0:
            if page == 1 and not batch:
                break
            raise CloudflareAPIError(200)
        if total_pages < page:
            raise CloudflareAPIError(200)
        if page >= total_pages:
            break
    else:
        raise CloudflareAPIError(200)
    return results

def _expected_name(value: str | None, label: str) -> str | None:
    """Validate an optional exact resource-name requirement from trusted CLI config."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value != value.strip() or len(value) > 253:
        raise ValueError(f"{label} must be a trimmed name no longer than 253 characters.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{label} contains an invalid control character.")
    return value


def inspect_cloudflare(
    account_id: str,
    token: str,
    get_json: Callable = _request_json,
    *,
    expected_worker: str | None = None,
    expected_r2_bucket: str | None = None,
    expected_pages_project: str | None = None,
    expected_zone: str | None = None,
) -> dict:
    """Inventory Cloudflare resources and optionally require exact RF983 resource names.

    Expected names are optional because the account may not yet have provisioned
    RF983 resources. When supplied, a different resource of the same class does
    not satisfy the requirement. This function remains strictly read-only.
    """
    if not isinstance(account_id, str) or not ACCOUNT_ID.fullmatch(account_id):
        raise ValueError("A 32-character Cloudflare account ID is required.")
    if not isinstance(token, str) or len(token) < 20 or any(ch.isspace() for ch in token):
        raise ValueError("A valid Cloudflare API token is required.")
    expected = {
        "workers": _expected_name(expected_worker, "Expected Worker name"),
        "r2": _expected_name(expected_r2_bucket, "Expected R2 bucket name"),
        "pages": _expected_name(expected_pages_project, "Expected Pages project name"),
        "zones": _expected_name(expected_zone, "Expected DNS zone name"),
    }

    components = {}
    try:
        account_payload = get_json(f"/accounts/{account_id}", token)
        if not isinstance(account_payload, dict):
            raise CloudflareAPIError(200)
        account = account_payload.get("result")
        settings = account.get("settings") if isinstance(account, dict) else None
        enforced = settings.get("enforce_twofactor") if isinstance(settings, dict) else None
        if type(enforced) is not bool:
            raise CloudflareAPIError(200)
        components["account_security"] = {
            "state": "configured" if enforced else "not_enforced",
            "count": 1,
        }
    except CloudflareAPIError as exc:
        components["account_security"] = {
            "state": "error",
            "count": None,
            "http_status": exc.status,
            "error_codes": list(exc.codes),
        }
    # A missing workers.dev subdomain is a real setup blocker. GET only: never
    # open the dashboard or call PUT, because that can create account resources.
    try:
        subdomain_payload = get_json(f"/accounts/{account_id}/workers/subdomain", token)
        if not isinstance(subdomain_payload, dict):
            raise CloudflareAPIError(200)
        subdomain = subdomain_payload.get("result")
        name = subdomain.get("subdomain") if isinstance(subdomain, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise CloudflareAPIError(200)
        components["workers_subdomain"] = {"state": "configured", "count": 1}
    except CloudflareAPIError as exc:
        if 10007 in exc.codes:
            components["workers_subdomain"] = {"state": "missing", "count": 0}
        else:
            components["workers_subdomain"] = {
                "state": "error",
                "count": None,
                "http_status": exc.status,
                "error_codes": list(exc.codes),
            }

    # These limits and pagination modes match each endpoint's Cloudflare API schema:
    # Workers scripts is an unpaginated list; R2 uses cursors; Pages caps per_page at 10;
    # Zones caps per_page at 50.
    endpoints = {
        "workers": (f"/accounts/{account_id}/workers/scripts", "none", 1),
        "r2": (f"/accounts/{account_id}/r2/buckets", "cursor", 1000),
        "pages": (f"/accounts/{account_id}/pages/projects", "page", 10),
        "zones": (f"/zones?account.id={account_id}", "page", 50),
    }
    for name, (path, pagination, per_page) in endpoints.items():
        try:
            items = _all_results(path, token, get_json, pagination=pagination, per_page=per_page)
            wanted = expected[name]
            if wanted is None:
                matched = None
                state = "configured" if items else "missing"
            else:
                def resource_name(item: object) -> str | None:
                    if not isinstance(item, dict):
                        return None
                    key = "id" if name == "workers" else "name"
                    value = item.get(key)
                    return value if isinstance(value, str) else None

                actual_names = [resource_name(item) for item in items]
                if name == "zones":
                    matched = any(
                        actual is not None and actual.rstrip(".").casefold() == wanted.rstrip(".").casefold()
                        for actual in actual_names
                    )
                else:
                    matched = wanted in actual_names
                state = "configured" if matched else "missing"
            components[name] = {
                "state": state,
                "count": len(items),
                **({"expected_name": wanted, "matched": matched} if wanted is not None else {}),
            }
        except CloudflareAPIError as exc:
            if name == "r2" and 10042 in exc.codes:
                components[name] = {"state": "disabled", "count": 0}
            else:
                components[name] = {
                    "state": "error",
                    "count": None,
                    "http_status": exc.status,
                    "error_codes": list(exc.codes),
                }

    blockers = [
        f"{name}: {value['state']}"
        for name, value in components.items()
        if value["state"] != "configured"
    ]
    return {
        "schema_version": 1,
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "account_id": account_id,
        "read_only": True,
        "ready": not blockers,
        "components": components,
        "blockers": blockers,
        "scope": (
            "read-only inventory of the Workers subdomain and scripts, R2 buckets, Pages projects and DNS zones; "
            "does not deploy resources, configure DNS, test public reachability, establish a "
            "24/7 broadcast host, or prove stream health"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", default=os.environ.get("RF983_CLOUDFLARE_ACCOUNT_ID", ""))
    parser.add_argument("--token-env", default="CLOUDFLARE_API_TOKEN",
                        help="environment variable containing the read-only API token")
    parser.add_argument("--expected-worker", default=os.environ.get("RF983_CLOUDFLARE_WORKER", ""),
                        help="optional exact Worker script name required for RF983")
    parser.add_argument("--expected-r2-bucket", default=os.environ.get("RF983_CLOUDFLARE_R2_BUCKET", ""),
                        help="optional exact R2 bucket name required for RF983")
    parser.add_argument("--expected-pages-project", default=os.environ.get("RF983_CLOUDFLARE_PAGES_PROJECT", ""),
                        help="optional exact Pages project name required for RF983")
    parser.add_argument("--expected-zone", default=os.environ.get("RF983_CLOUDFLARE_ZONE", ""),
                        help="optional exact DNS zone name required for RF983")
    args = parser.parse_args()
    token = os.environ.get(args.token_env, "")
    try:
        report = inspect_cloudflare(
            args.account_id, token,
            expected_worker=args.expected_worker or None,
            expected_r2_bucket=args.expected_r2_bucket or None,
            expected_pages_project=args.expected_pages_project or None,
            expected_zone=args.expected_zone or None,
        )
    except ValueError as exc:
        print(f"CONFIGURATION BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ready"] else (2 if any(
        item["state"] == "error" for item in report["components"].values()
    ) else 1)


if __name__ == "__main__":
    raise SystemExit(main())
