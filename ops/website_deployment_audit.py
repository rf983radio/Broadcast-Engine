#!/usr/bin/env python3
"""Fail-closed audit of the deployed RF983 public website and its local assets.

This is a read-only static deployment check. It never contacts the configured
endpoints, changes files, starts services, or prints configured URLs/secrets.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from website_release_manifest import verify_manifest

_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
_IMPORT_RE = re.compile(r"@import\s+(?:url\(\s*)?(['\"])(.*?)\1", re.IGNORECASE)
_SECRET_KEY_RE = re.compile(
    r"(?im)(?:^|[,{]\s*)(?:['\"])?(?:password|token|secret|api[_-]?key|authorization)"
    r"(?:['\"])?\s*:"
)
_PLACEHOLDER_HOSTS = {
    "example.com", "example.org", "example.net", "localhost",
    "your-domain", "your-host", "change-me", "changeme",
}
_PLACEHOLDER_LABELS = {"example", "invalid", "localhost", "test", "your-domain", "your-host", "changeme"}
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _srcset_urls(value: str) -> list[str]:
    """Extract srcset URLs while keeping commas inside data: URLs intact."""
    urls: list[str] = []
    index = 0
    while index < len(value):
        while index < len(value) and (value[index].isspace() or value[index] == ","):
            index += 1
        if index >= len(value):
            break
        start = index
        is_data = value[index:index + 5].lower() == "data:"
        while index < len(value) and not value[index].isspace() and (is_data or value[index] != ","):
            index += 1
        candidate = value[start:index].strip()
        if candidate:
            urls.append(candidate)
        while index < len(value) and value[index] != ",":
            index += 1
        if index < len(value):
            index += 1
    return urls


class _ResourceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.resources: list[str] = []
        self.has_base_href = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value for key, value in attrs}
        if tag.lower() == "base" and values.get("href") is not None:
            self.has_base_href = True
        if tag.lower() == "script" and values.get("src"):
            self.resources.append(values["src"] or "")
        elif tag.lower() == "link" and values.get("href"):
            rel = set((values.get("rel") or "").lower().split())
            if rel & {"stylesheet", "icon", "manifest", "apple-touch-icon",
                      "preload", "modulepreload", "mask-icon"}:
                self.resources.append(values["href"] or "")
        if tag.lower() in {"img", "source"} and values.get("srcset"):
            self.resources.extend(_srcset_urls(values["srcset"] or ""))
        if tag.lower() in {"img", "audio", "source", "video", "iframe", "embed", "track"}:
            for attribute in ("src", "poster"):
                if values.get(attribute):
                    self.resources.append(values[attribute] or "")
        elif tag.lower() == "object" and values.get("data"):
            self.resources.append(values["data"] or "")
        elif tag.lower() == "input" and (values.get("type") or "").lower() == "image" and values.get("src"):
            self.resources.append(values["src"] or "")


def _safe_root(root: Path) -> Path:
    if not root.is_absolute():
        raise ValueError("site root must be an absolute path")
    for component in (root, *root.parents):
        if component.is_symlink():
            raise PermissionError("site root path must not contain symbolic links")
    if not root.is_dir():
        raise ValueError("site root must be an existing directory")
    return root


def _resolve_local_resource(root: Path, raw: str) -> Path:
    parsed = urlsplit(raw.strip())
    if not raw.strip() or parsed.scheme or parsed.netloc or raw.strip().startswith("//"):
        raise ValueError("external or empty website resource reference")
    decoded = unquote(parsed.path)
    if not decoded or decoded.startswith("/"):
        raise ValueError("website resource must use a relative path")
    parts = PurePosixPath(decoded).parts
    if any(part in {"..", "."} for part in parts):
        raise ValueError("website resource path traversal is not allowed")
    target = root.joinpath(*parts)
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("website resource path contains a symbolic link")
    if not target.is_file():
        raise ValueError("referenced website asset is missing or not a regular file")
    return target


def _configured_url(config_text: str, key: str) -> tuple[bool, str]:
    matches = list(re.finditer(
        rf"\b{re.escape(key)}\s*:\s*(['\"])(.*?)\1", config_text, re.DOTALL
    ))
    if not matches:
        return False, "required public endpoint setting is missing"
    # JavaScript object literals silently use the last duplicate property.
    # Reject ambiguous definitions rather than auditing a value the browser
    # may not ultimately use.
    if len(matches) != 1:
        return False, "public endpoint setting must be defined exactly once"
    value = matches[0].group(2).strip()
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.hostname:
            return False, "public endpoint must be an absolute HTTPS URL"
        if parsed.username or parsed.password:
            return False, "public endpoint must not contain embedded credentials"
        if parsed.query or parsed.fragment:
            return False, "public endpoint must not contain a query string or fragment"
        if key == "apiBaseUrl" and parsed.path not in ("", "/"):
            return False, "public API base URL must be origin-only because the website appends /api routes"
        port = parsed.port  # Reject malformed ports without echoing the URL.
        if port not in (None, 443):
            return False, "public endpoint must use standard HTTPS port 443"
        host = parsed.hostname.rstrip(".").lower()
        if host in _PLACEHOLDER_HOSTS or any(
            label in _PLACEHOLDER_LABELS for label in host.split(".")
        ) or host.endswith((".local", ".internal", ".invalid", ".example", ".test", ".localhost")):
            return False, "public endpoint still uses a placeholder or non-public hostname"
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
            labels = host.split(".")
            if len(labels) < 2 or any(not _HOST_LABEL.fullmatch(label) for label in labels):
                return False, "public endpoint hostname is not valid public DNS syntax"
        if address is not None and not address.is_global:
            return False, "public endpoint must not use a private or non-global IP address"
        if key == "streamUrl" and parsed.path != "/stream":
            return False, "public stream endpoint path must be exactly /stream"
    except ValueError:
        return False, "public endpoint URL is malformed"
    return True, "configured HTTPS endpoint has no embedded credentials"


def audit_site(site_root: Path, *, expected_stream_url: str | None = None, expected_api_base_url: str | None = None, expected_source_revision: str | None = None) -> dict:
    """Return a redacted, fail-closed static deployment audit."""
    root = _safe_root(site_root)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    required = ("index.html", "config.js", "styles.css")
    required_ok = True
    for name in required:
        try:
            _resolve_local_resource(root, name)
        except (OSError, ValueError) as exc:
            required_ok = False
            add("required_" + name.replace(".", "_"), False, str(exc))
        else:
            add("required_" + name.replace(".", "_"), True, "required deployment file is present")
    if not required_ok:
        add("website_resource_integrity", False, "resource graph cannot be fully checked until required files exist")
        add("public_endpoint_configuration", False, "configuration cannot be checked until config.js exists")
        return _report(checks)

    manifest_report = verify_manifest(root)
    manifest_checks = manifest_report.get("checks", [])
    manifest_ok = bool(manifest_report.get("ok")) and isinstance(manifest_checks, list)
    add(
        "website_release_manifest_integrity",
        manifest_ok,
        "deployed website files match the recorded release snapshot"
        if manifest_ok else "release manifest is missing, malformed, unsafe or does not match deployed files",
    )
    source_revision = manifest_report.get("source_revision") if manifest_ok else None
    if expected_source_revision is not None:
        expected_valid = (
            isinstance(expected_source_revision, str)
            and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", expected_source_revision) is not None
        )
        add(
            "website_source_revision_alignment",
            expected_valid and source_revision == expected_source_revision,
            "deployed website source revision matches the approved release commit"
            if expected_valid and source_revision == expected_source_revision
            else "deployed website source revision is missing, invalid or differs from the approved release commit",
        )

    index = (root / "index.html").read_text(encoding="utf-8")
    config = (root / "config.js").read_text(encoding="utf-8")
    parser = _ResourceParser()
    parser.feed(index)
    parser.close()
    add(
        "website_base_url_policy",
        not parser.has_base_href,
        "relative website assets resolve from the document root"
        if not parser.has_base_href else
        "HTML base href is not permitted because it changes browser resource resolution",
    )

    resource_errors: list[str] = []
    css_files: set[Path] = set()
    pending = list(parser.resources)
    checked: set[Path] = set()
    while pending:
        raw = pending.pop()
        try:
            target = _resolve_local_resource(root, raw)
        except (OSError, ValueError) as exc:
            resource_errors.append(str(exc))
            continue
        if target in checked:
            continue
        checked.add(target)
        if target.suffix.lower() == ".css":
            css = target.read_text(encoding="utf-8")
            references = [match.group(2).strip() for match in _URL_RE.finditer(css)]
            references.extend(match.group(2).strip() for match in _IMPORT_RE.finditer(css))
            for reference in references:
                if not reference or reference.startswith(("data:", "#")):
                    continue
                # Queue CSS imports as well as checking their existence so a
                # nested stylesheet cannot hide a remote or unsafe dependency.
                pending.append(reference)
        elif target.name == "manifest.webmanifest":
            try:
                manifest = json.loads(target.read_text(encoding="utf-8"))
                icons = manifest.get("icons", []) if isinstance(manifest, dict) else None
                if not isinstance(icons, list):
                    raise ValueError("web app manifest icons must be a list")
                for icon in icons:
                    if not isinstance(icon, dict) or not isinstance(icon.get("src"), str):
                        raise ValueError("web app manifest icon entry is invalid")
                    pending.append(icon["src"])
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                resource_errors.append(str(exc))
    add(
        "website_resource_integrity",
        not resource_errors,
        "all " + str(len(checked)) + " referenced local resources exist and remain inside the site root"
        if not resource_errors else "one or more website resources are missing, external or unsafe",
    )

    endpoint_results = [_configured_url(config, "streamUrl"),
                        _configured_url(config, "apiBaseUrl")]
    endpoint_ok = all(item[0] for item in endpoint_results)
    if expected_stream_url is not None:
        stream_match = re.search(
            r"\bstreamUrl\s*:\s*(['\"])(.*?)\1", config, re.DOTALL
        )
        configured_stream = stream_match.group(2).strip() if stream_match else ""
        expected_stream = expected_stream_url.strip() if isinstance(expected_stream_url, str) else ""
        aligned = bool(expected_stream) and configured_stream == expected_stream
        checks.append({
            "name": "public_stream_endpoint_alignment",
            "ok": aligned,
            "detail": "server STREAM_URL matches the stream URL configured in the public player"
            if aligned else "server STREAM_URL is missing or does not match the public player's stream URL",
        })
    if expected_api_base_url is not None:
        api_matches = list(re.finditer(
            r"\bapiBaseUrl\s*:\s*(['\"])(.*?)\1", config, re.DOTALL
        ))
        configured_api = api_matches[0].group(2).strip() if len(api_matches) == 1 else ""
        expected_api = expected_api_base_url.strip() if isinstance(expected_api_base_url, str) else ""
        aligned = bool(expected_api) and configured_api == expected_api
        checks.append({
            "name": "public_api_endpoint_alignment",
            "ok": aligned,
            "detail": "server public API base URL matches website configuration"
            if aligned else "server public API base URL is missing or does not match website configuration",
        })
    add(
        "public_endpoint_configuration",
        endpoint_ok,
        "stream and public API endpoints are configured as HTTPS URLs"
        if endpoint_ok else "stream/API configuration is missing, insecure, credential-bearing or placeholder-based",
    )

    secret_keys = bool(_SECRET_KEY_RE.search(config))
    add(
        "public_config_secret_hygiene",
        not secret_keys,
        "no credential-like configuration keys were found"
        if not secret_keys else "public config contains a credential-like key; remove secrets from browser-delivered files",
    )
    return _report(checks, source_revision=source_revision)


def _report(checks: list[dict], *, source_revision: str | None = None) -> dict:
    failed = sum(not item["ok"] for item in checks)
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ok": failed == 0,
        "decision": "GO" if failed == 0 else "NO_GO",
        "summary": {"passed": len(checks) - failed, "failed": failed, "total": len(checks)},
        "checks": checks,
        "source_revision": source_revision,
        "scope": (
            "read-only static website deployment audit; does not resolve DNS, contact endpoints, "
            "prove domain ownership, test TLS certificates, decode public audio or certify uptime"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", required=True, help="absolute path to the deployed website document root")
    parser.add_argument("--json", action="store_true", help="print a machine-readable redacted report")
    args = parser.parse_args()
    try:
        report = audit_site(Path(args.site_root))
    except (OSError, ValueError) as exc:
        print("RF983 website deployment audit could not run: " + str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("RF983 WEBSITE DEPLOYMENT: " + report["decision"])
        for check in report["checks"]:
            print(("[PASS] " if check["ok"] else "[FAIL] ") + check["name"] + ": " + check["detail"])
        print("Summary: {passed} passed, {failed} failed".format(**report["summary"]))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
