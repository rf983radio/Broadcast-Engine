"""Sanitized, operator-maintained RF983 infrastructure inventory.

The inventory is descriptive configuration, not a live host discovery mechanism.
Only explicitly allowlisted fields are returned by the authenticated operator API.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(os.environ.get(
    "RF983_INFRASTRUCTURE_INVENTORY_FILE",
    os.environ.get("RF983_DATA_DIR", "/var/lib/rf983") + "/infrastructure-inventory.json",
))
_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_LABEL_MAX = 80
_MAX_ITEMS = 100
_NODE_FIELDS = {"id", "name", "role", "status", "cpu_cores", "memory_mb", "storage_gb", "managed_by"}
_SERVICE_FIELDS = {"id", "name", "category", "status", "managed_by"}
_STATUSES = {"planned", "provisioning", "online", "degraded", "offline", "maintenance", "unknown"}


def _label(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > _LABEL_MAX:
        raise ValueError(f"{field} must be a non-empty string of at most {_LABEL_MAX} characters")
    return value.strip()


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("inventory item id has an invalid format")
    return value


def _status(value: Any) -> str:
    if value not in _STATUSES:
        raise ValueError("inventory status is not allowed")
    return value


def _capacity(value: Any, field: str, maximum: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ValueError(f"{field} must be an integer between 0 and {maximum}")
    return value


def _items(raw: Any, *, kind: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > _MAX_ITEMS:
        raise ValueError(f"{kind} must be a list containing at most {_MAX_ITEMS} items")
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"each {kind} entry must be an object")
        allowed = _NODE_FIELDS if kind == "nodes" else _SERVICE_FIELDS
        if set(item) - allowed:
            raise ValueError(f"{kind} entry contains unsupported fields")
        clean = {
            "id": _identifier(item.get("id")),
            "name": _label(item.get("name"), "name"),
            "status": _status(item.get("status", "unknown")),
            "managed_by": _label(item.get("managed_by", "RF983"), "managed_by"),
        }
        if kind == "nodes":
            clean["role"] = _label(item.get("role"), "role")
            clean["cpu_cores"] = _capacity(item.get("cpu_cores"), "cpu_cores", 4096)
            clean["memory_mb"] = _capacity(item.get("memory_mb"), "memory_mb", 16_777_216)
            clean["storage_gb"] = _capacity(item.get("storage_gb"), "storage_gb", 1_000_000)
        else:
            clean["category"] = _label(item.get("category"), "category")
        result.append(clean)
    ids = [item["id"] for item in result]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{kind} entry ids must be unique")
    return result


def read_inventory(path: Path | str | None = None) -> dict[str, Any]:
    """Return a validated, secret-free inventory summary."""
    source = Path(path) if path is not None else DEFAULT_PATH
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"available": False, "source": "not_configured", "nodes": [], "services": [],
                "counts": {"nodes": 0, "services": 0}}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"available": False, "source": "unreadable", "nodes": [], "services": [],
                "counts": {"nodes": 0, "services": 0}}
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        return {"available": False, "source": "invalid", "nodes": [], "services": [],
                "counts": {"nodes": 0, "services": 0}}
    try:
        nodes = _items(raw.get("nodes", []), kind="nodes")
        services = _items(raw.get("services", []), kind="services")
        updated_at = raw.get("updated_at")
        if updated_at is not None:
            updated_at = _label(updated_at, "updated_at")
        return {
            "available": True,
            "source": "operator_configured",
            "schema_version": 1,
            "updated_at": updated_at,
            "nodes": nodes,
            "services": services,
            "counts": {
                "nodes": len(nodes),
                "services": len(services),
                "online_nodes": sum(item["status"] == "online" for item in nodes),
                "online_services": sum(item["status"] == "online" for item in services),
            },
        }
    except (TypeError, ValueError):
        return {"available": False, "source": "invalid", "nodes": [], "services": [],
                "counts": {"nodes": 0, "services": 0}}
