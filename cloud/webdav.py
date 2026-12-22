"""Small, credential-safe Nextcloud WebDAV client for RF983 Cloud workflows.

Credentials are supplied at runtime via environment variables; never put them in URLs,
command arguments, logs, or source control.
"""
from __future__ import annotations

import base64
import math
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET


class WebDAVError(RuntimeError):
    """Sanitised WebDAV operation failure; never includes response bodies or credentials."""


class _RejectRedirects(HTTPRedirectHandler):
    """Never follow redirects: credentials and WebDAV methods stay origin-bound."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class NextcloudWebDAV:
    def __init__(
        self,
        base_url: str,
        username: str | None = None,
        app_password: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise ValueError("Nextcloud URL must be an absolute HTTP(S) URL.")
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("Nextcloud URL contains an invalid port.") from None
        if port is not None and not 1 <= port <= 65535:
            raise ValueError("Nextcloud URL contains an invalid port.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Nextcloud URL must not contain credentials, query or fragment.")
        if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("HTTP is permitted only for localhost; use HTTPS remotely.")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Request timeout must be a positive finite number.")
        if not username or not app_password:
            raise ValueError("A Nextcloud username and app password are required.")
        if any(ord(char) < 32 for char in username + app_password):
            raise ValueError("Credentials contain unsupported control characters.")
        self.base_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))
        self.username = username
        self._authorization = "Basic " + base64.b64encode(
            (username + ":" + app_password).encode("utf-8")
        ).decode("ascii")
        self.timeout = timeout

    @classmethod
    def from_environment(cls) -> "NextcloudWebDAV":
        return cls(
            os.environ.get("RF983_CLOUD_URL", ""),
            os.environ.get("RF983_CLOUD_USER", ""),
            os.environ.get("RF983_CLOUD_APP_PASSWORD", ""),
        )

    @staticmethod
    def _path(path: str) -> str:
        if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
            raise ValueError("WebDAV path must be a non-empty relative path.")
        parts = path.split("/")
        if path.startswith("/") or path.endswith("/") or any(part in ("", ".", "..") for part in parts):
            raise ValueError("WebDAV path must not be absolute or traverse parent directories.")
        return "/".join(quote(part, safe="") for part in parts)

    def _request(
        self,
        method: str,
        path: str,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ):
        target = self.base_url + "/remote.php/dav/files/" + quote(self.username, safe="") + "/" + path
        request_headers = {"Authorization": self._authorization, "User-Agent": "RF983-Cloud/1.0"}
        request_headers.update(headers or {})
        request = Request(target, data=data, headers=request_headers, method=method)
        try:
            # A fresh opener with redirects disabled prevents Authorization or MOVE
            # Destination headers from being replayed to a different origin.
            opener = build_opener(_RejectRedirects())
            return opener.open(request, timeout=self.timeout)
        except HTTPError as exc:
            # Do not expose response body, URL, auth header, or server diagnostics.
            raise WebDAVError(f"Nextcloud WebDAV returned HTTP {exc.code} for {method}.") from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise WebDAVError(f"Nextcloud WebDAV {method} request failed.") from None

    def list_directory(self, path: str = "") -> list[dict[str, str]]:
        encoded = "" if path == "" else self._path(path)
        with self._request(
            "PROPFIND", encoded,
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
            data=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/><d:getlastmodified/><d:getcontenttype/></d:prop></d:propfind>',
        ) as response:
            if response.status != 207:
                raise WebDAVError(f"Nextcloud WebDAV PROPFIND returned HTTP {response.status}.")
            payload = response.read(2 * 1024 * 1024 + 1)
        if len(payload) > 2 * 1024 * 1024:
            raise WebDAVError("Nextcloud directory listing exceeded the 2 MiB safety limit.")
        # Accept UTF-8 only and reject XML markup declarations before parsing.
        # This blocks DTD/entity expansion and encoding-based bypasses in a response
        # from a compromised or misconfigured WebDAV endpoint.
        try:
            xml_text = payload.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise WebDAVError("Nextcloud WebDAV XML must use UTF-8 encoding.") from None
        if "<!" in xml_text:
            raise WebDAVError("Nextcloud WebDAV XML contains a prohibited markup declaration.")
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            raise WebDAVError("Nextcloud returned an invalid WebDAV XML response.") from None
        entries: list[dict[str, str]] = []
        for item in root.findall("{DAV:}response"):
            href = item.findtext("{DAV:}href", default="")
            prop = item.find(".//{DAV:}prop")
            if prop is None:
                continue
            resource_type = prop.find("{DAV:}resourcetype")
            is_collection = resource_type is not None and resource_type.find("{DAV:}collection") is not None
            entries.append({
                "href": href,
                "name": href.rstrip("/").rsplit("/", 1)[-1],
                "type": "directory" if is_collection else "file",
                "size": prop.findtext("{DAV:}getcontentlength", default=""),
                "modified": prop.findtext("{DAV:}getlastmodified", default=""),
                "content_type": prop.findtext("{DAV:}getcontenttype", default=""),
            })
        return entries

    def create_directory(self, path: str) -> None:
        with self._request("MKCOL", self._path(path)) as response:
            if response.status not in (200, 201, 204):
                raise WebDAVError(f"Nextcloud WebDAV MKCOL returned HTTP {response.status}.")

    def upload(self, path: str, content: bytes, content_type: str = "application/octet-stream") -> None:
        if not isinstance(content, bytes):
            raise TypeError("Upload content must be bytes.")
        if len(content) > 64 * 1024 * 1024:
            raise ValueError("Upload exceeds the 64 MiB safety limit.")
        if not isinstance(content_type, str) or any(ord(char) < 32 or ord(char) == 127 for char in content_type):
            raise ValueError("Content type contains unsupported control characters.")
        with self._request(
            "PUT", self._path(path), data=content,
            headers={"Content-Type": content_type},
        ) as response:
            if response.status not in (200, 201, 204):
                raise WebDAVError(f"Nextcloud WebDAV PUT returned HTTP {response.status}.")

    def download(self, path: str, max_bytes: int = 64 * 1024 * 1024) -> bytes:
        if max_bytes < 1:
            raise ValueError("Download size limit must be positive.")
        with self._request("GET", self._path(path)) as response:
            data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise WebDAVError("Download exceeded the configured size limit.")
        return data

    def delete(self, path: str) -> None:
        with self._request("DELETE", self._path(path)) as response:
            if response.status not in (200, 202, 204):
                raise WebDAVError(f"Nextcloud WebDAV DELETE returned HTTP {response.status}.")

    def move(self, source: str, destination: str) -> None:
        source_path, destination_path = self._path(source), self._path(destination)
        destination_url = (
            self.base_url + "/remote.php/dav/files/" + quote(self.username, safe="") + "/" + destination_path
        )
        with self._request(
            "MOVE", source_path,
            headers={"Destination": destination_url, "Overwrite": "F"},
        ) as response:
            if response.status not in (201, 204):
                raise WebDAVError(f"Nextcloud WebDAV MOVE returned HTTP {response.status}.")
