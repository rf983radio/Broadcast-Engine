"""Atomic command handoff between the authenticated API and one playout process."""
from __future__ import annotations
import json, os, secrets, tempfile, time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from playout_status import RuntimeStatus

COMMAND_TTL_SECONDS = 30

def command_paths(status_path=None):
    status = Path(status_path or os.environ.get("RF983_PLAYOUT_STATUS_FILE", Path(__file__).resolve().parent / "data" / "playout-status.json"))
    return (Path(os.environ.get("RF983_PLAYOUT_COMMAND_FILE", status.with_name("playout-command.json"))),
            Path(os.environ.get("RF983_PLAYOUT_COMMAND_RESULT_FILE", status.with_name("playout-command-result.json"))))

def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path); os.chmod(path, 0o600)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise

def enqueue_skip(*, status_path=None, command_path=None, result_path=None,
                 on_requested: Callable[[dict[str, Any]], None] | None = None):
    status_file = Path(status_path or os.environ.get("RF983_PLAYOUT_STATUS_FILE", Path(__file__).resolve().parent / "data" / "playout-status.json"))
    live = RuntimeStatus.read(status_file)
    if live.get("stale") or live.get("state") != "playing" or not isinstance(live.get("item_id"), str):
        raise ValueError("skip is only available while a fresh track is playing")
    default_command, _ = command_paths(status_file)
    target = Path(command_path or default_command)
    now = time.time()
    command = {"id": secrets.token_urlsafe(12), "action": "skip",
               "target_item_id": live["item_id"], "issued_at": now,
               "expires_at": now + COMMAND_TTL_SECONDS}
    # Persist the operator's intent before making the command visible to playout.
    # The audit event means "requested", not "accepted" or "executed".
    if on_requested is not None:
        on_requested(dict(command))
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(command, f, sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
        try: os.link(tmp, target)
        except FileExistsError: raise ValueError("another playout command is still pending")
    finally:
        try: os.unlink(tmp)
        except OSError: pass
    return {"command_id": command["id"], "action": "skip",
            "target_item_id": command["target_item_id"], "state": "queued"}

def consume_command(*, current_item_id, command_path=None, result_path=None, now=None):
    default_command, default_result = command_paths()
    source, result = Path(command_path or default_command), Path(result_path or default_result)
    try: raw = source.read_text(encoding="utf-8")
    except FileNotFoundError: return False
    try:
        cmd = json.loads(raw)
        if not isinstance(cmd, dict): raise ValueError("invalid command")
        cid = cmd.get("id")
        valid = cmd.get("action") == "skip" and isinstance(cid, str) and isinstance(cmd.get("target_item_id"), str) and isinstance(cmd.get("expires_at"), (int, float))
        if not valid: state, message = "rejected", "invalid command"
        elif (time.time() if now is None else now) > cmd["expires_at"]: state, message = "expired", "command expired before playout acknowledged it"
        elif cmd["target_item_id"] != current_item_id: state, message = "rejected", "the targeted item is no longer playing"
        else: state, message = "accepted", "skip accepted by playout"
        source.unlink(missing_ok=True)
        _atomic_json(result, {"command_id": cid if isinstance(cid, str) else None,
            "action": cmd.get("action") if isinstance(cmd.get("action"), str) else None,
            "target_item_id": cmd.get("target_item_id") if isinstance(cmd.get("target_item_id"), str) else None,
            "state": state, "message": message, "acknowledged_at": datetime.now(timezone.utc).isoformat()})
        return state == "accepted"
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        try: source.unlink(missing_ok=True)
        except OSError: pass
        _atomic_json(result, {"command_id": None, "action": None, "target_item_id": None,
            "state": "rejected", "message": "malformed command",
            "acknowledged_at": datetime.now(timezone.utc).isoformat()})
        return False

def read_command_result(result_path=None):
    if result_path is None: _, result_path = command_paths()
    try:
        value = json.loads(Path(result_path).read_text(encoding="utf-8"))
        if not isinstance(value, dict): raise ValueError("invalid result")
        keys = {"command_id", "action", "target_item_id", "state", "message", "acknowledged_at"}
        return {key: value.get(key) for key in keys}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"state": "none", "message": "No command acknowledgement is available."}
