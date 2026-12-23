"""Read-only RF983 CLOUD control API with scoped bearer access and durable audit.

The API is deliberately stdlib-only and binds to loopback by default. Put it behind
an RF983-managed HTTPS reverse proxy; never expose this listener directly.
"""
from __future__ import annotations

import datetime as dt
import http.client
import hmac
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import time
from urllib.parse import urlsplit
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_COMPOSE_STATUS = Path("/run/rf983-cloud/compose-status.json")
MAX_STATUS_BYTES = 64 * 1024
MAX_STATUS_AGE_SECONDS = 120
REQUIRED_SERVICES = ("database", "redis", "nextcloud", "cron")
MAX_AUDIT_BYTES = 16 * 1024 * 1024
MAX_AUDIT_LINE_BYTES = 4096


class ConfigurationError(RuntimeError):
    """Unsafe or incomplete API configuration."""


class AuditError(RuntimeError):
    """Audit evidence could not be durably recorded or safely read."""


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_compose_services(raw: str) -> dict[str, dict[str, str]]:
    """Parse Compose JSON-lines output; malformed rows fail the whole snapshot."""
    services: dict[str, dict[str, str]] = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError("invalid Compose row")
        name = item.get("Service") or item.get("Name")
        if not isinstance(name, str) or not name or name in services:
            raise ValueError("invalid or duplicate Compose service")
        services[name] = {
            "state": str(item.get("State") or item.get("Status") or "unknown").lower(),
            "health": str(item.get("Health") or "").lower(),
        }
    return services


class AuditLog:
    """Append-only, bounded JSONL audit log; never records credentials or request data."""

    def __init__(self, path: Path, max_bytes: int = MAX_AUDIT_BYTES):
        self.path = Path(path)
        self.max_bytes = max_bytes
        if not self.path.is_absolute() or max_bytes < MAX_AUDIT_LINE_BYTES:
            raise ConfigurationError("Audit path must be absolute and its size limit valid.")

    def _open(self) -> int:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent_info = self.path.parent.lstat()
        if not stat.S_ISDIR(parent_info.st_mode) or stat.S_ISLNK(parent_info.st_mode) or parent_info.st_mode & 0o077:
            raise AuditError("Audit directory must be a private, non-symlink directory.")
        if hasattr(os, "geteuid") and parent_info.st_uid != os.geteuid():
            raise AuditError("Audit directory owner is not the service account.")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        flags |= getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise AuditError("Audit destination is not a regular file.")
        if info.st_mode & 0o077:
            os.close(fd)
            raise AuditError("Audit destination permissions are too broad.")
        if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
            os.close(fd)
            raise AuditError("Audit destination owner is not the service account.")
        if info.st_size >= self.max_bytes:
            os.close(fd)
            raise AuditError("Audit log reached its configured size limit.")
        return fd

    def append(self, *, route: str, actor: str, outcome: str, status: int) -> None:
        record = {
            "timestamp": utc_now(),
            "event": "api.request",
            "route": route,
            "actor": actor,
            "outcome": outcome,
            "status": status,
        }
        payload = (json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
        if len(payload) > MAX_AUDIT_LINE_BYTES:
            raise AuditError("Audit record exceeded its size limit.")
        fd = self._open()
        try:
            if os.fstat(fd).st_size + len(payload) > self.max_bytes:
                raise AuditError("Audit log reached its configured size limit.")
            written = os.write(fd, payload)
            if written != len(payload):
                raise AuditError("Audit record could not be written completely.")
            os.fsync(fd)
        finally:
            os.close(fd)

    def recent(self, limit: int = 50) -> list[dict[str, object]]:
        if not 1 <= limit <= 100:
            raise ValueError("Audit limit must be between 1 and 100.")
        if not self.path.exists():
            return []
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.path, flags)
        except OSError as exc:
            raise AuditError("Audit log could not be opened safely.") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise AuditError("Audit log is not a protected regular file.")
            if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
                raise AuditError("Audit log owner is not the service account.")
            if info.st_size > self.max_bytes:
                raise AuditError("Audit log exceeds its configured size limit.")
            with os.fdopen(fd, "r", encoding="utf-8", closefd=False) as stream:
                lines = stream.read().splitlines()[-limit:]
            records = []
            for line in lines:
                item = json.loads(line)
                if not isinstance(item, dict) or set(item) != {
                    "timestamp", "event", "route", "actor", "outcome", "status"
                }:
                    raise AuditError("Audit log contains an invalid record.")
                records.append(item)
            return records
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise AuditError("Audit log could not be verified.") from exc
        finally:
            os.close(fd)


def check_nextcloud_status(url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """Probe only a loopback status endpoint; do not follow redirects or disclose host data."""
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.port not in (None, 80) or not parsed.path.startswith("/")):
            return False, "Nextcloud status target is not an allowed loopback HTTP URL."
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout)
        try:
            connection.request("GET", parsed.path, headers={"Connection": "close"})
            response = connection.getresponse()
            response.read(1024)
            if response.status == 200:
                return True, "Nextcloud status endpoint responded successfully."
            return False, f"Nextcloud status endpoint returned HTTP {response.status}."
        finally:
            connection.close()
    except (OSError, http.client.HTTPException, ValueError, socket.timeout):
        return False, "Nextcloud status endpoint is unavailable."


class Diagnostics:
    def __init__(self, *, compose_status_path: Path = DEFAULT_COMPOSE_STATUS,
                 status_owner_uid: int | None = 0,
                 status_url: str = "http://127.0.0.1:8088/status.php",
                 data_path: Path = Path("/var/lib/rf983-cloud/data")):
        self.compose_status_path = Path(compose_status_path)
        self.status_owner_uid = status_owner_uid
        self.status_url = status_url
        self.data_path = Path(data_path)

    def _compose_snapshot(self) -> dict[str, dict[str, str]]:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.compose_status_path, flags)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o027
                    or info.st_size > MAX_STATUS_BYTES
                    or (self.status_owner_uid is not None and info.st_uid != self.status_owner_uid)):
                raise ValueError("unsafe compose status snapshot")
            raw = os.read(fd, MAX_STATUS_BYTES + 1)
            if len(raw) > MAX_STATUS_BYTES:
                raise ValueError("oversized compose status snapshot")
        finally:
            os.close(fd)
        document = json.loads(raw.decode("utf-8"))
        if not isinstance(document, dict) or set(document) != {"observed_at", "services"}:
            raise ValueError("invalid compose status document")
        observed = dt.datetime.fromisoformat(str(document["observed_at"]).replace("Z", "+00:00"))
        age = (dt.datetime.now(dt.timezone.utc) - observed).total_seconds()
        if observed.tzinfo is None or age < -30 or age > MAX_STATUS_AGE_SECONDS:
            raise ValueError("stale compose status snapshot")
        raw_services = document["services"]
        if not isinstance(raw_services, dict):
            raise ValueError("invalid compose service map")
        services = {}
        for name, value in raw_services.items():
            if name not in REQUIRED_SERVICES or not isinstance(value, dict) or set(value) != {"state", "health"}:
                raise ValueError("invalid compose service entry")
            state, health = value["state"], value["health"]
            if not isinstance(state, str) or not isinstance(health, str):
                raise ValueError("invalid compose service state")
            services[name] = {"state": state.lower(), "health": health.lower()}
        return services

    def snapshot(self) -> dict[str, object]:
        checks: dict[str, dict[str, object]] = {}
        services: dict[str, dict[str, str]] = {}
        try:
            services = self._compose_snapshot()
            missing = sorted(set(REQUIRED_SERVICES) - services.keys())
            unhealthy = sorted(name for name in set(REQUIRED_SERVICES) & services.keys()
                               if services[name]["state"] != "running"
                               or services[name]["health"] == "unhealthy")
            ok = not missing and not unhealthy
            checks["compose"] = {
                "ok": ok,
                "detail": "Required services are running." if ok else "One or more required services are missing or unhealthy.",
            }
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            checks["compose"] = {"ok": False, "detail": "Compose status snapshot is unavailable, stale or invalid."}
        checks["nextcloud"] = dict(zip(("ok", "detail"), check_nextcloud_status(self.status_url)))
        try:
            usage = shutil.disk_usage(self.data_path)
            checks["storage"] = {
                "ok": usage.free > 0,
                "detail": "Configured data filesystem is accessible." if usage.free > 0 else "Configured data filesystem has no free space.",
            }
            storage = {"total_bytes": usage.total, "free_bytes": usage.free,
                       "used_percent": round((usage.used / usage.total) * 100, 1) if usage.total else None}
        except OSError:
            checks["storage"] = {"ok": False, "detail": "Configured data filesystem is unavailable."}
            storage = None
        healthy = all(bool(item["ok"]) for item in checks.values())
        return {
            "healthy": healthy,
            "observed_at": utc_now(),
            "checks": checks,
            "services": {name: services[name] for name in REQUIRED_SERVICES if name in services},
            "storage": storage,
        }


class ControlAPI:
    """WSGI application with operator/admin roles and read-only routes."""

    def __init__(self, *, operator_token: str, admin_token: str, audit: AuditLog,
                 diagnostics: Diagnostics | None = None):
        if (len(operator_token) < 32 or len(admin_token) < 32
                or operator_token == admin_token):
            raise ConfigurationError("Distinct operator and admin tokens of at least 32 characters are required.")
        self.operator_token = operator_token
        self.admin_token = admin_token
        self.audit = audit
        self.diagnostics = diagnostics or Diagnostics()

    @classmethod
    def from_environment(cls) -> "ControlAPI":
        operator = os.environ.get("RF983_CLOUD_API_OPERATOR_TOKEN", "")
        admin = os.environ.get("RF983_CLOUD_API_ADMIN_TOKEN", "")
        audit_path = Path(os.environ.get(
            "RF983_CLOUD_AUDIT_PATH", "/var/lib/rf983-cloud/audit/events.jsonl"
        ))
        status_url = os.environ.get(
            "RF983_CLOUD_STATUS_URL", "http://127.0.0.1:8088/status.php"
        )
        data_path = Path(os.environ.get("RF983_CLOUD_DATA_PATH", "/var/lib/rf983-cloud/data"))
        status_path = Path(os.environ.get("RF983_CLOUD_COMPOSE_STATUS_FILE", str(DEFAULT_COMPOSE_STATUS)))
        return cls(operator_token=operator, admin_token=admin, audit=AuditLog(audit_path),
                   diagnostics=Diagnostics(compose_status_path=status_path, status_url=status_url, data_path=data_path))

    def _response(self, start_response, status: str, payload: dict[str, object]):
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        start_response(status, [("Content-Type", "application/json; charset=utf-8"),
                                ("Content-Length", str(len(body))),
                                ("Cache-Control", "no-store"),
                                ("X-Content-Type-Options", "nosniff")])
        return [body]

    def __call__(self, environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "")
        routes = {
            "/health/ready": ("operator", "ready"),
            "/v1/inventory": ("operator", "inventory"),
            "/v1/diagnostics": ("operator", "diagnostics"),
            "/v1/audit": ("admin", "audit"),
        }
        if method != "GET":
            return self._response(start_response, "405 Method Not Allowed", {"error": "method_not_allowed"})
        if path == "/health/live":
            return self._response(start_response, "200 OK", {"status": "alive"})
        route = routes.get(path)
        if route is None:
            return self._response(start_response, "404 Not Found", {"error": "not_found"})
        required_role, action = route
        auth = environ.get("HTTP_AUTHORIZATION", "")
        token = auth[7:] if isinstance(auth, str) and auth.startswith("Bearer ") and len(auth) <= 4096 else ""
        token_bytes = token.encode("utf-8")
        role = "admin" if token and hmac.compare_digest(token_bytes, self.admin_token.encode("utf-8")) else (
            "operator" if token and hmac.compare_digest(token_bytes, self.operator_token.encode("utf-8")) else "anonymous"
        )
        allowed = role == "admin" or (role == "operator" and required_role == "operator")
        status_code = 200 if allowed else (403 if role == "operator" else 401)
        outcome = "allowed" if allowed else "denied"
        try:
            self.audit.append(route=action, actor=role, outcome=outcome, status=status_code)
        except AuditError:
            return self._response(start_response, "503 Service Unavailable", {"error": "audit_unavailable"})
        if not allowed:
            return self._response(start_response, "403 Forbidden" if status_code == 403 else "401 Unauthorized",
                                   {"error": "forbidden" if status_code == 403 else "unauthorized"})
        if action == "ready":
            snapshot = self.diagnostics.snapshot()
            return self._response(start_response, "200 OK" if snapshot["healthy"] else "503 Service Unavailable",
                                  {"ready": snapshot["healthy"]})
        if action == "inventory":
            return self._response(start_response, "200 OK", {
                "source": "repository-declared",
                "services": [
                    {"name": "nextcloud", "role": "file-platform"},
                    {"name": "database", "role": "metadata-database"},
                    {"name": "redis", "role": "locking-cache"},
                    {"name": "cron", "role": "background-jobs"},
                    {"name": "control-api", "role": "read-only-policy-and-diagnostics"},
                ],
                "mutations_enabled": False,
            })
        if action == "diagnostics":
            return self._response(start_response, "200 OK", self.diagnostics.snapshot())
        try:
            limit_text = environ.get("QUERY_STRING", "")
            limit = 50
            if limit_text:
                if not limit_text.startswith("limit=") or "&" in limit_text:
                    raise ValueError
                limit = int(limit_text[6:])
            return self._response(start_response, "200 OK", {"events": self.audit.recent(limit)})
        except (ValueError, AuditError):
            return self._response(start_response, "400 Bad Request", {"error": "invalid_or_unavailable_audit_query"})


def main() -> int:
    try:
        app = ControlAPI.from_environment()
    except (ConfigurationError, OSError):
        print("RF983 CLOUD Control API configuration is incomplete or unsafe.", flush=True)
        return 2
    host = os.environ.get("RF983_CLOUD_API_BIND", "127.0.0.1")
    if host not in {"127.0.0.1", "::1", "localhost"}:
        print("RF983 CLOUD Control API may bind only to loopback.", flush=True)
        return 2
    try:
        port = int(os.environ.get("RF983_CLOUD_API_PORT", "8090"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print("RF983 CLOUD Control API port is invalid.", flush=True)
        return 2
    with make_server(host, port, app) as server:
        print("RF983 CLOUD Control API listening on loopback.", flush=True)
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
