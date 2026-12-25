#!/usr/bin/env python3
"""RF983 RADIO broadcast control API.

This first milestone provides a small, dependency-free control plane. It does
not produce or host audio; connect it to the verified Part 1 audio pipeline
before claiming a live broadcast.
"""
from __future__ import annotations

import json
import os
import secrets
import stat
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlsplit

from playout_status import RuntimeStatus
from request_guard import RequestRateLimiter

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("RF983_DATA_DIR", ROOT / "data"))
DATA_FILE = DATA_DIR / "state.json"
MAX_STATE_BYTES = 16 * 1024 * 1024
HOST = os.environ.get("RF983_HOST", "127.0.0.1")
PORT = int(os.environ.get("RF983_PORT", "8783"))
OPERATOR_TOKEN = os.environ.get("RF983_OPERATOR_TOKEN", "")


def _configured_operator_rate_limit() -> int:
    try:
        value = int(os.environ.get("RF983_OPERATOR_RATE_LIMIT", "120"))
    except (TypeError, ValueError):
        value = 120
    return max(10, min(value, 1000))


_OPERATOR_LIMITER = RequestRateLimiter(
    limit=_configured_operator_rate_limit(), window_seconds=60, max_clients=1024
)


_LOCK = threading.RLock()
_DEFAULT = {
    "playlists": [],
    "programmes": [],
    "news": [],
    "tracks": [],
    "now_playing": {
        "title": None, "artist": None, "album": None,
        "programme": None, "status": "offline", "updated_at": None
    },
    "events": []
}


def _normalise_origin(value: str) -> str | None:
    """Return a canonical HTTP(S) origin; reject paths, credentials and wildcards."""
    if not isinstance(value, str) or not value or value == "*":
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            return None
        port = parsed.port
        scheme = parsed.scheme.lower()
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
            host = f"{host}:{port}"
        return f"{scheme}://{host}"
    except ValueError:
        return None


def _configured_public_origins() -> frozenset[str]:
    raw = os.environ.get("RF983_PUBLIC_WEB_ORIGINS")
    if raw is None:
        raw = os.environ.get("RF983_CORS_ORIGIN", "")
    origins = set()
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        normalised = _normalise_origin(entry)
        if normalised is None:
            raise ValueError("RF983_PUBLIC_WEB_ORIGINS must contain exact HTTP(S) origins only")
        origins.add(normalised)
    return frozenset(origins)


PUBLIC_WEB_ORIGINS = _configured_public_origins()


def _is_public_read_path(path: str) -> bool:
    return path == "/api/live" or path.startswith("/api/public/")

def _open_data_directory() -> int:
    """Open the configured data directory without following symlink components."""
    raw_path = os.path.abspath(os.fspath(DATA_DIR))
    if raw_path == os.sep:
        raise OSError("state directory cannot be the filesystem root")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise OSError("platform lacks safe no-follow directory traversal support")
    current_fd = os.open(os.sep, flags)
    try:
        for component in (part for part in raw_path.split(os.sep) if part):
            try:
                next_fd = os.open(component, flags, dir_fd=current_fd)
            except FileNotFoundError:
                os.mkdir(component, 0o700, dir_fd=current_fd)
                next_fd = os.open(component, flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd
        info = os.fstat(current_fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise OSError("state directory must be a real directory owned by the service account")
        if stat.S_IMODE(info.st_mode) & 0o077:
            os.fchmod(current_fd, 0o700)
        result_fd = current_fd
        current_fd = -1
        return result_fd
    finally:
        if current_fd >= 0:
            os.close(current_fd)


def _read_state_file(directory_fd: int) -> dict[str, Any]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(DATA_FILE.name, flags, dir_fd=directory_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size > MAX_STATE_BYTES):
            raise ValueError("state file must be a bounded, service-owned regular file")
        if stat.S_IMODE(info.st_mode) & 0o077:
            os.fchmod(fd, 0o600)
            info = os.fstat(fd)
        raw = bytearray()
        while len(raw) <= MAX_STATE_BYTES:
            chunk = os.read(fd, min(1024 * 1024, MAX_STATE_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        after = os.fstat(fd)
        signature_before = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        signature_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        if signature_before != signature_after or len(raw) != info.st_size or len(raw) > MAX_STATE_BYTES:
            raise ValueError("state file changed while being read or exceeds its size limit")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("state must be a JSON object")
        for key, default in _DEFAULT.items():
            value.setdefault(key, json.loads(json.dumps(default)))
        return value
    finally:
        os.close(fd)


def _load_state() -> dict[str, Any]:
    directory_fd = _open_data_directory()
    try:
        try:
            return _read_state_file(directory_fd)
        except FileNotFoundError:
            _save_state(_DEFAULT)
            return json.loads(json.dumps(_DEFAULT))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            raise RuntimeError(f"Cannot load broadcast state: {type(exc).__name__}") from exc
    finally:
        os.close(directory_fd)


def _save_state(state: dict[str, Any]) -> None:
    payload = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(payload) > MAX_STATE_BYTES:
        raise ValueError("broadcast state exceeds its size limit")
    directory_fd = _open_data_directory()
    temporary = ".state-" + secrets.token_hex(16) + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = -1
    try:
        fd = os.open(temporary, flags, 0o600, dir_fd=directory_fd)
        remaining = memoryview(payload)
        while remaining:
            try:
                written = os.write(fd, remaining)
            except InterruptedError:
                continue
            if written <= 0:
                raise OSError("short write while persisting broadcast state")
            remaining = remaining[written:]
        os.fsync(fd)
        os.fchmod(fd, 0o600)
        os.close(fd)
        fd = -1
        # Replacing a destination symlink replaces the link itself; it never
        # follows the link to overwrite an unrelated file.
        os.replace(temporary, DATA_FILE.name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    except Exception:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except OSError:
            pass
        raise
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(directory_fd)


_STATE = _load_state()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _valid_text(value: Any, field: str, maximum: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f"{field} must be a non-empty string of at most {maximum} characters")
    return value.strip()


def _operator_authorized(header: str | None) -> bool:
    return bool(OPERATOR_TOKEN) and secrets.compare_digest(
        header or "", f"Bearer {OPERATOR_TOKEN}"
    )


def _public_listener_health() -> dict[str, Any]:
    """Expose only fresh independent listener-decode state, never probe URLs."""
    try:
        from watchdog_status import read_status
        watchdog_path = Path(os.environ.get("RF983_WATCHDOG_STATUS_FILE", "/var/lib/rf983/watchdog-status.json"))
        report = read_status(watchdog_path)
        if not report.get("available"):
            return {"status": "unknown", "verified": False, "checked_at": None}
        if report.get("stale"):
            status = "stale"
        else:
            state = report.get("state")
            probe = report.get("last_probe")
            if state == "healthy" and isinstance(probe, dict) and probe.get("audio_decoded") is True:
                status = "healthy"
            elif state in {"starting", "degraded", "offline", "recovering", "stopped"}:
                status = state
            else:
                status = "unknown"
        checked_at = report.get("last_checked_at") or report.get("updated_at")
        return {
            "status": status,
            "verified": status == "healthy",
            "checked_at": checked_at if isinstance(checked_at, str) else None,
        }
    except Exception:
        return {"status": "unknown", "verified": False, "checked_at": None}


class Handler(BaseHTTPRequestHandler):
    server_version = "RF983-Control/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # BaseHTTPRequestHandler logs the full request line, including query
        # values. Keep the path and status while never copying query strings
        # (which may contain credentials accidentally supplied by a client).
        safe_args = list(args)
        if safe_args and isinstance(safe_args[0], str) and safe_args[0] == self.requestline:
            safe_path = urlparse(self.path).path[:512]
            safe_args[0] = f"{self.command} {safe_path} {self.request_version}"
        super().log_message(fmt, *safe_args)

    def _send(self, status: int, payload: dict[str, Any], *, public_read: bool = False, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if public_read:
            self.send_header("Vary", "Origin")
            origin = _normalise_origin(self.headers.get("Origin", ""))
            if origin and origin in PUBLIC_WEB_ORIGINS:
                self.send_header("Access-Control-Allow-Origin", origin)
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "connect-src 'self' http: https:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("Content-Type must be application/json")
        raw_size = self.headers.get("Content-Length")
        if raw_size is None or not raw_size.isascii() or not raw_size.isdigit():
            raise ValueError("Invalid Content-Length")
        size = int(raw_size)
        if size < 1 or size > 256_000:
            raise ValueError("Request body must be between 1 and 256000 bytes")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ValueError("Request body is incomplete")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object")
        return value

    def _require_operator(self) -> bool:
        # Use the socket peer address, not spoofable X-Forwarded-For values.
        peer = self.client_address[0] if self.client_address else "unknown"
        allowed, retry_after = _OPERATOR_LIMITER.allow(peer)
        if not allowed:
            self._send(429, {
                "error": "operator request rate limit exceeded",
                "retry_after": retry_after,
            }, headers={"Retry-After": str(retry_after)})
            return False
        if not _operator_authorized(self.headers.get("Authorization")):
            self._send(401, {"error": "operator authentication required"})
            return False
        return True

    def do_OPTIONS(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        origin = _normalise_origin(self.headers.get("Origin", ""))
        if not _is_public_read_path(path) or not origin or origin not in PUBLIC_WEB_ORIGINS:
            self.send_response(403)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Accept")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/operator":
            try:
                page = (ROOT / "operator_studio.html").read_bytes()
                self._send_html(page)
            except OSError:
                self._send(404, {"error": "operator studio is unavailable"})
            return
        if path.startswith("/api/public/"):
            try:
                from automation_api import STORE, RECURRING
                from public_api import dispatch_public
                status_path = Path(os.environ.get("RF983_PLAYOUT_STATUS_FILE", str(DATA_DIR / "playout-status.json")))
                status, payload = dispatch_public("GET", self.path, STORE, RECURRING, status_path)
                self._send(status, payload, public_read=True)
            except Exception:
                self._send(500, {"error": "public information service unavailable"}, public_read=True)
            return
        if path.startswith("/api/v2/"):
            if not self._require_operator():
                return
            try:
                if path == "/api/v2/playout/commands/latest":
                    from playout_control import read_command_result
                    self._send(200, read_command_result())
                    return
                if path == "/api/v2/backups/status":
                    from backup_status import read_backup_status
                    self._send(200, read_backup_status())
                    return
                if path == "/api/v2/diagnostics":
                    from automation_api import STORE
                    from diagnostics import build_report
                    self._send(200, build_report(STORE))
                    return
                if path == "/api/v2/infrastructure/inventory":
                    from infrastructure_inventory import read_inventory
                    inventory_path = os.environ.get("RF983_INFRASTRUCTURE_INVENTORY_FILE")
                    self._send(200, read_inventory(inventory_path) if inventory_path else read_inventory())
                    return
                if path == "/api/v2/watchdog/status":
                    from watchdog_status import read_status
                    self._send(200, read_status())
                    return
                if path == "/api/v2/watchdog/events":
                    from watchdog_status import read_events
                    from urllib.parse import parse_qs
                    raw_limit = parse_qs(urlparse(self.path).query).get("limit", ["20"])[0]
                    try:
                        limit = int(raw_limit)
                    except ValueError:
                        self._send(400, {"error": "limit must be an integer"})
                        return
                    self._send(200, read_events(limit=limit))
                    return
                if path == "/api/v2/monitor/status":
                    from monitor_status import read_report
                    self._send(200, read_report())
                    return
                if path == "/api/v2/listeners/summary":
                    from listener_intelligence import ListenerStore
                    from urllib.parse import parse_qs
                    raw_hours = parse_qs(urlparse(self.path).query).get("hours", ["24"])[0]
                    try:
                        hours = int(raw_hours)
                        report = ListenerStore().summary(hours=hours)
                    except (TypeError, ValueError):
                        self._send(400, {"error": "hours must be an integer from 1 to 720"})
                        return
                    self._send(200, report)
                    return
                if path == "/api/v2/monitor/history":
                    from monitor_status import read_report
                    from urllib.parse import parse_qs
                    raw_limit = parse_qs(urlparse(self.path).query).get("limit", ["20"])[0]
                    try: limit = int(raw_limit)
                    except ValueError:
                        self._send(400, {"error": "limit must be an integer"})
                        return
                    report = read_report()
                    self._send(200, {"available": report["available"], "items": report.get("history", [])[-max(1, min(limit, 100)):]})
                    return
                from automation_api import dispatch
                status, payload = dispatch("GET", self.path)
                self._send(status, payload)
            except Exception:
                self._send(500, {"error": "automation service unavailable"})
            return
        status_path = Path(os.environ.get("RF983_PLAYOUT_STATUS_FILE", str(DATA_DIR / "playout-status.json")))
        live = RuntimeStatus.read(status_path)
        listener = _public_listener_health()
        public_live = {
            "status": "offline" if live.get("stale") or live.get("state") in {"offline", "stopped", "unknown"} else live.get("state"),
            "title": live.get("title") if not live.get("stale") else None,
            "kind": live.get("kind") if not live.get("stale") else None,
            "item_id": live.get("item_id") if not live.get("stale") else None,
            "updated_at": live.get("updated_at"),
            "stale": bool(live.get("stale", True)),
            "listener_status": listener["status"],
            "listener_verified": listener["verified"],
            "listener_checked_at": listener["checked_at"],
        }
        with _LOCK:
            if path == "/health":
                self._send(200, {"ok": True, "service": "rf983-broadcast-control",
                                 "audio_pipeline": "connected" if public_live["status"] == "playing" else "not_connected",
                                 "live_status": public_live["status"],
                                 "public_listener": public_live["listener_status"]})
            elif path == "/api/live":
                self._send(200, public_live, public_read=True)
            elif path == "/api/now-playing":
                now = RuntimeStatus.read(status_path)
                active = not now.get("stale") and now.get("state") == "playing"
                self._send(200, {
                    "status": "playing" if active else "offline",
                    "title": now.get("title") if active else None,
                    "artist": now.get("artist") if active else None,
                    "kind": now.get("kind") if active else None,
                    "language": now.get("language") if active else None,
                    "programme": now.get("programme") if active else None,
                    "started_at": now.get("started_at") if active else None,
                    "updated_at": now.get("updated_at"),
                    "stale": not active,
                })
            elif path == "/api/playlists":
                self._send(200, {"items": _STATE["playlists"]})
            elif path == "/api/programmes":
                self._send(200, {"items": _STATE["programmes"]})
            elif path == "/api/news":
                self._send(200, {"items": _STATE["news"]})
            elif path == "/api/events":
                self._send(200, {"items": _STATE["events"][-50:]})
            else:
                self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/")
        if not self._require_operator():
            return
        try:
            body = self._body()
            if path.startswith("/api/v2/"):
                from automation_api import dispatch
                status, payload = dispatch("POST", self.path, body)
                self._send(status, payload)
                return
            with _LOCK:
                if path == "/api/playlists":
                    name = _valid_text(body.get("name"), "name")
                    playlist = {"id": secrets.token_urlsafe(9), "name": name,
                                "track_ids": body.get("track_ids", []), "created_at": _now()}
                    if not isinstance(playlist["track_ids"], list) or not all(isinstance(x, str) for x in playlist["track_ids"]):
                        raise ValueError("track_ids must be an array of strings")
                    _STATE["playlists"].append(playlist)
                    result = playlist
                elif path == "/api/programmes":
                    programme = {
                        "id": secrets.token_urlsafe(9),
                        "name": _valid_text(body.get("name"), "name"),
                        "description": str(body.get("description", ""))[:1000],
                        "start_time": _valid_text(body.get("start_time"), "start_time", 40),
                        "end_time": _valid_text(body.get("end_time"), "end_time", 40),
                        "timezone": _valid_text(body.get("timezone", "Asia/Kolkata"), "timezone", 80),
                        "playlist_id": body.get("playlist_id"),
                    }
                    _STATE["programmes"].append(programme)
                    result = programme
                elif path == "/api/news":
                    item = {"id": secrets.token_urlsafe(9),
                            "title": _valid_text(body.get("title"), "title"),
                            "language": "ml",
                            "media_path": _valid_text(body.get("media_path"), "media_path", 500),
                            "scheduled_at": _valid_text(body.get("scheduled_at"), "scheduled_at", 40)}
                    _STATE["news"].append(item)
                    result = item
                elif path == "/api/now-playing":
                    _STATE["now_playing"] = {
                        "title": body.get("title"),
                        "artist": body.get("artist"),
                        "album": body.get("album"),
                        "programme": body.get("programme"),
                        "status": body.get("status", "on_air"),
                        "updated_at": _now(),
                    }
                    result = _STATE["now_playing"]
                else:
                    self._send(404, {"error": "not found"})
                    return
                _STATE["events"].append({"at": _now(), "type": "operator_update", "resource": path})
                _save_state(_STATE)
            self._send(201, {"item": result})
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send(400, {"error": str(exc)})
        except OSError:
            self._send(500, {"error": "unable to persist state"})

    def do_PUT(self) -> None:
        path = urlparse(self.path).path.rstrip("/")
        if not path.startswith("/api/v2/"):
            self._send(404, {"error": "not found"})
            return
        if not self._require_operator():
            return
        try:
            body = self._body()
            from automation_api import dispatch
            status, payload = dispatch("PUT", self.path, body)
            self._send(status, payload)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send(400, {"error": str(exc)})
        except Exception:
            self._send(500, {"error": "automation service unavailable"})

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path.rstrip("/")
        if not path.startswith("/api/v2/"):
            self._send(404, {"error": "not found"})
            return
        if not self._require_operator():
            return
        try:
            body = self._body()
            from automation_api import dispatch
            status, payload = dispatch("PATCH", self.path, body)
            self._send(status, payload)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send(400, {"error": str(exc)})
        except Exception:
            self._send(500, {"error": "automation service unavailable"})

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path.rstrip("/")
        if not path.startswith("/api/v2/"):
            self._send(404, {"error": "not found"})
            return
        if not self._require_operator():
            return
        try:
            from automation_api import dispatch
            status, payload = dispatch("DELETE", self.path)
            self._send(status, payload)
        except Exception:
            self._send(500, {"error": "automation service unavailable"})

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        super().log_request(code, size)


def main() -> None:
    if not OPERATOR_TOKEN:
        raise SystemExit("Set RF983_OPERATOR_TOKEN before starting the operator API.")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"RF983 control API listening on http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
