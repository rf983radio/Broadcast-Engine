#!/usr/bin/env python3
"""Bounded HTTPS edge probe for the RF983 public website and radio stream."""
from __future__ import annotations
import argparse, json, os, sys, urllib.error, urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit
from typing import Callable

DENIED_PATHS = ("/operator", "/api/v2/", "/admin/", "/status.xsl")
ALLOWED_DENIAL_STATUS = {401, 403, 404, 410}
MAX_READ_BYTES = 65536
DEFAULT_READ_BYTES = 4096

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _safe_base_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("public base URL must be an absolute HTTPS origin")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("public base URL must not contain credentials")
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("public base URL must not contain a path, query or fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("public base URL contains an invalid port") from exc
    if port not in (None, 443):
        raise ValueError("public base URL must use standard HTTPS port 443")
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    return f"https://{host}"

def probe_public_edge(base_url: str, *, timeout: float = 8.0,
                      read_bytes: int = DEFAULT_READ_BYTES,
                      opener: Callable | None = None) -> dict:
    origin = _safe_base_url(base_url)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout must be a positive number")
    if isinstance(read_bytes, bool) or not isinstance(read_bytes, int) or not 1 <= read_bytes <= MAX_READ_BYTES:
        raise ValueError(f"read_bytes must be between 1 and {MAX_READ_BYTES}")
    if opener is None:
        opener = urllib.request.build_opener(_NoRedirect())
    checks = []
    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
    def request(path):
        req = urllib.request.Request(origin + path, headers={"User-Agent": "RF983-Edge-Audit/1.0"})
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            return exc

    try:
        with request("/") as response:
            status = getattr(response, "status", None) or response.getcode()
            headers = response.headers
            add("website_https_status", status == 200,
                "public website returned HTTP 200" if status == 200 else f"public website returned HTTP {status}")
            hsts = headers.get("Strict-Transport-Security", "")
            hsts_ok = any(part.strip().lower().startswith("max-age=")
                          and part.strip().split("=", 1)[-1].isdigit()
                          and int(part.strip().split("=", 1)[-1]) > 0 for part in hsts.split(";"))
            add("strict_transport_security", hsts_ok,
                "HSTS with a positive max-age is present" if hsts_ok else "HSTS with a positive max-age is missing")
            nosniff = headers.get("X-Content-Type-Options", "").strip().lower() == "nosniff"
            add("content_type_nosniff", nosniff,
                "X-Content-Type-Options is nosniff" if nosniff else "X-Content-Type-Options nosniff is missing")
            frame = headers.get("X-Frame-Options", "").strip().lower() in {"deny", "sameorigin"}
            add("frame_ancestors_legacy_header", frame,
                "X-Frame-Options blocks cross-origin framing" if frame else "X-Frame-Options must be DENY or SAMEORIGIN")
            referrer = headers.get("Referrer-Policy", "").strip().lower()
            ref_ok = referrer in {"no-referrer", "same-origin", "strict-origin", "strict-origin-when-cross-origin"}
            add("referrer_policy", ref_ok,
                "Referrer-Policy is restrictive" if ref_ok else "a restrictive Referrer-Policy is missing")
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        add("website_https_status", False, "public website request failed or timed out")
        for name in ("strict_transport_security", "content_type_nosniff", "frame_ancestors_legacy_header", "referrer_policy"):
            add(name, False, "security headers unavailable because website request failed")

    try:
        req = urllib.request.Request(origin + "/stream",
            headers={"User-Agent": "RF983-Edge-Audit/1.0", "Icy-MetaData": "0"})
        with opener.open(req, timeout=timeout) as response:
            status = getattr(response, "status", None) or response.getcode()
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            accepted = content_type.startswith("audio/") or content_type in {"application/ogg", "application/octet-stream"}
            payload = response.read(read_bytes) if status == 200 else b""
            add("public_stream_http_status", status == 200,
                "public stream returned HTTP 200" if status == 200 else f"public stream returned HTTP {status}")
            add("public_stream_content_type", status == 200 and accepted,
                "stream response has an audio-compatible content type" if accepted else "stream response is not audio-compatible")
            add("public_stream_bytes", bool(payload),
                f"received a bounded {len(payload)}-byte stream sample" if payload else "no stream bytes received")
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        for name in ("public_stream_http_status", "public_stream_content_type", "public_stream_bytes"):
            add(name, False, "public stream request failed or timed out")

    for path in DENIED_PATHS:
        try:
            with request(path) as response:
                status = getattr(response, "status", None) or response.getcode()
            ok = status in ALLOWED_DENIAL_STATUS
            detail = f"restricted path returned HTTP {status}" if ok else f"restricted path unexpectedly returned HTTP {status}"
        except urllib.error.HTTPError as exc:
            ok = exc.code in ALLOWED_DENIAL_STATUS
            detail = f"restricted path returned HTTP {exc.code}" if ok else f"restricted path unexpectedly returned HTTP {exc.code}"
            exc.close()
        except (OSError, urllib.error.URLError, TimeoutError, ValueError):
            ok, detail = False, "restricted-path request failed or timed out"
        add("restricted_path_" + path.strip("/").replace("/", "_").replace(".", "_"), ok, detail)

    failed = sum(not item["ok"] for item in checks)
    return {"schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(),
            "ready": failed == 0, "passed": len(checks)-failed, "failed": failed, "checks": checks,
            "scope": "bounded public HTTPS edge probe; verifies selected response headers, a limited stream byte sample and denial of selected private paths; does not decode audio, certify uptime, test capacity, audit DNS or prove ownership"}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("RF983_PUBLIC_BASE_URL", ""))
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--read-bytes", type=int, default=DEFAULT_READ_BYTES)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not args.base_url:
        print("Provide --base-url or set RF983_PUBLIC_BASE_URL.", file=sys.stderr); return 2
    try:
        report = probe_public_edge(args.base_url, timeout=args.timeout, read_bytes=args.read_bytes)
    except ValueError as exc:
        print(f"RF983 public edge audit failed: {exc}", file=sys.stderr); return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['name']}: {item['detail']}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed"); print(report["scope"])
    return 0 if report["ready"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
