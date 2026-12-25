#!/usr/bin/env python3
"""Read-only, local stdio MCP gateway for RF983's authenticated control API.

This process exposes a deliberately small allowlist. It never accepts arbitrary
URLs, paths, shell commands, file paths, or mutating operations.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

SERVER_NAME = "rf983-mcp-gateway"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"
MAX_LINE_BYTES = 256_000
MAX_RESPONSE_BYTES = 64_000
TIMEOUT_SECONDS = 5

TOOLS: dict[str, dict[str, Any]] = {
    "rf983.system.health": {
        "description": "Read sanitized health state from the local RF983 control API.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "path": "/health",
    },
    "rf983.server.diagnostics": {
        "description": "Read the RF983 operator diagnostics report; no host secrets are returned.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "path": "/api/v2/diagnostics",
    },
    "rf983.server.inventory": {
        "description": "Read the sanitized, operator-maintained RF983 node and service inventory. This is configuration, not live host discovery.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "path": "/api/v2/infrastructure/inventory",
    },
    "rf983.monitor.status": {
        "description": "Read the latest independent RF983 infrastructure monitor status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "path": "/api/v2/monitor/status",
    },
    "rf983.watchdog.status": {
        "description": "Read the credential-redacted RF983 listener watchdog status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "path": "/api/v2/watchdog/status",
    },
    "rf983.backups.status": {
        "description": "Read RF983 local backup freshness and verification status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "path": "/api/v2/backups/status",
    },
    "rf983.listeners.summary": {
        "description": "Read aggregate listener counts for a bounded time window; no listener identities are exposed.",
        "inputSchema": {
            "type": "object",
            "properties": {"hours": {"type": "integer", "minimum": 1, "maximum": 720}},
            "additionalProperties": False,
        },
        "path": "/api/v2/listeners/summary",
    },
}

_SECRET_KEY = re.compile(r"(token|password|secret|credential|private.?key|authorization|cookie)", re.I)
_BEARER = re.compile(r"(?i)Bearer\s+[A-Za-z0-9._~+/-]+=*")
_URL_CREDENTIALS = re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@", re.I)


def _base_url() -> str:
    raw = os.environ.get("RF983_MCP_CONTROL_API_URL", "http://127.0.0.1:8783").strip()
    parsed = urlsplit(raw)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment):
        raise RuntimeError("RF983_MCP_CONTROL_API_URL must be a plain HTTP(S) origin")
    host = parsed.hostname.lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("MCP gateway only permits a loopback control API")
    return f"{parsed.scheme}://{parsed.netloc}"


def _sanitize(value: Any, token: str = "") -> Any:
    if isinstance(value, dict):
        return {str(k): ("[REDACTED]" if _SECRET_KEY.search(str(k)) else _sanitize(v, token))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize(item, token) for item in value[:200]]
    if isinstance(value, str):
        text = _BEARER.sub("Bearer [REDACTED]", value)
        text = _URL_CREDENTIALS.sub(r"\1[REDACTED]@", text)
        if token:
            text = text.replace(token, "[REDACTED]")
        return text[:4000]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:1000]


def _call_control_api(path: str, query: str = "") -> dict[str, Any]:
    token = os.environ.get("RF983_OPERATOR_TOKEN", "")
    if not token or len(token) < 24:
        raise RuntimeError("RF983_OPERATOR_TOKEN must be configured with at least 24 characters")
    url = _base_url() + path + query
    request = Request(url, headers={
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "RF983-MCP-Gateway/0.1",
    }, method="GET")
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if response.status != 200:
                raise RuntimeError(f"RF983 control API returned HTTP {response.status}")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        raise RuntimeError(f"RF983 control API returned HTTP {exc.code}") from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError("RF983 control API is unavailable") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise RuntimeError("RF983 control API response exceeded the safety limit")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("RF983 control API returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise RuntimeError("RF983 control API returned an unexpected response")
    safe = _sanitize(payload, token)
    return safe if isinstance(safe, dict) else {"status": "unavailable"}


def _tool_call(name: str, arguments: Any) -> dict[str, Any]:
    if name not in TOOLS:
        raise ValueError("Unknown RF983 tool")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    spec = TOOLS[name]
    allowed = set(spec["inputSchema"]["properties"])
    if set(arguments) - allowed:
        raise ValueError("Unexpected tool arguments")
    query = ""
    if name == "rf983.listeners.summary":
        hours = arguments.get("hours", 24)
        if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 720:
            raise ValueError("hours must be an integer from 1 to 720")
        query = f"?hours={hours}"
    return _call_control_api(spec["path"], query)


def _response(request_id: Any, result: dict[str, Any] | None = None,
              error: dict[str, Any] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
    message["error" if error else "result"] = error if error else result
    return message


def handle_message(message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _response(None, error={"code": -32600, "message": "Invalid JSON-RPC request"})
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    if not isinstance(method, str) or not isinstance(params, dict):
        return _response(request_id, error={"code": -32600, "message": "Invalid request"})
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return _response(request_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return _response(request_id, {})
    if method == "tools/list":
        return _response(request_id, {"tools": [
            {"name": name, "description": spec["description"], "inputSchema": spec["inputSchema"]}
            for name, spec in TOOLS.items()
        ]})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        try:
            result = _tool_call(name, arguments)
            return _response(request_id, {"content": [
                {"type": "text", "text": json.dumps(result, ensure_ascii=False, sort_keys=True)}
            ], "isError": False})
        except (ValueError, RuntimeError) as exc:
            return _response(request_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        except Exception:
            return _response(request_id, {"content": [
                {"type": "text", "text": "RF983 tool failed safely; inspect local service logs."}
            ], "isError": True})
    if request_id is None:
        return None
    return _response(request_id, error={"code": -32601, "message": "Method not found"})


def main() -> int:
    # MCP stdio transport: one UTF-8 JSON-RPC message per line; stdout is protocol-only.
    for raw in sys.stdin.buffer:
        if len(raw) > MAX_LINE_BYTES:
            continue
        try:
            message = json.loads(raw.decode("utf-8"))
            response = handle_message(message)
        except (UnicodeDecodeError, json.JSONDecodeError):
            response = _response(None, error={"code": -32700, "message": "Parse error"})
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
