"""Privacy-preserving identity binding for independent stream evidence reports."""
from __future__ import annotations

import hashlib
import ipaddress
import re
from urllib.parse import urlsplit


def endpoint_fingerprint(url: str) -> str:
    """Return a stable SHA-256 identity for a credential-free public HTTPS endpoint.

    The canonical URL is never returned or written to evidence. Query strings,
    fragments, credentials, non-standard ports and malformed hosts are rejected.
    """
    if not isinstance(url, str) or not url or any(char.isspace() for char in url):
        raise ValueError("stream URL must be a canonical HTTPS endpoint")
    try:
        parsed = urlsplit(url)
        port = parsed.port
        host = parsed.hostname
    except ValueError as exc:
        raise ValueError("stream URL has an invalid authority or port") from exc
    if (parsed.scheme.lower() != "https" or not host or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or port not in (None, 443) or not parsed.path.startswith("/")):
        raise ValueError("stream URL must be credential-free standard HTTPS without query or fragment")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            ascii_host = host.rstrip(".").encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("stream URL hostname is invalid") from exc
        if not ascii_host or re.fullmatch(r"[a-z0-9.-]+", ascii_host) is None:
            raise ValueError("stream URL hostname is invalid")
        authority = ascii_host
    else:
        authority = f"[{address.compressed}]" if address.version == 6 else address.compressed
    path = parsed.path or "/"
    canonical = f"https://{authority}{path}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
