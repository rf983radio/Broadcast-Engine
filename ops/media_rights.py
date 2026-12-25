#!/usr/bin/env python3
"""Fail-closed broadcast-rights audit for the RF983 media catalogue.

The registry is an operator-maintained JSON document. This tool verifies that
every enabled catalogue asset has current, explicit broadcast permission for
the requested territory. It does not determine whether a licence is legally
valid; operators must verify the underlying agreements and evidence.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from urllib.parse import quote
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath


def _catalogue_paths(database: Path) -> list[dict]:
    if not database.is_file():
        raise FileNotFoundError("automation database does not exist")
    uri = "file:" + quote(database.resolve().as_posix(), safe="/") + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.execute("PRAGMA query_only=ON")
            rows = []
            for table, column in (("tracks", "path"), ("news", "media_path")):
                rows.extend(
                    {"kind": table[:-1], "id": row[0], "path": row[1]}
                    for row in db.execute(
                        f"SELECT id,{column} FROM {table} WHERE enabled=1"
                    )
                )
            return rows
    except sqlite3.Error as exc:
        raise ValueError("automation database schema or integrity is invalid") from exc


def _valid_relative_path(value: object) -> bool:
    if not isinstance(value, str) or not value.strip() or "\\" in value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and all(part not in ("", ".", "..") for part in value.split("/"))


def audit_rights(database: Path, registry_path: Path, *, territory: str = "IN",
                 as_of: date | None = None) -> dict:
    if not re.fullmatch(r"[A-Z]{2}", territory):
        raise ValueError("territory must be a two-letter uppercase country code")
    today = as_of or date.today()
    if not registry_path.is_file():
        raise FileNotFoundError("rights registry does not exist")
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("rights registry is not valid UTF-8 JSON") from exc
    if not isinstance(registry, dict) or registry.get("schema_version") != 1:
        raise ValueError("unsupported rights registry schema")
    entries = registry.get("assets")
    if not isinstance(entries, list):
        raise ValueError("rights registry assets must be a list")

    by_path: dict[str, dict] = {}
    findings: list[dict] = []

    def add(code: str, detail: str, path: str | None = None) -> None:
        item = {"severity": "error", "code": code, "detail": detail}
        if path is not None:
            item["path"] = path[:500]
        findings.append(item)

    for entry in entries:
        if not isinstance(entry, dict) or not _valid_relative_path(entry.get("path")):
            add("invalid_registry_path", "Rights entry has an invalid relative media path.")
            continue
        path = entry["path"]
        if path in by_path:
            add("duplicate_registry_entry", "More than one rights entry exists for this path.", path)
        else:
            by_path[path] = entry

    catalogue = _catalogue_paths(database)
    checked = []
    used_paths = set()
    for asset in catalogue:
        path = asset["path"]
        if not _valid_relative_path(path):
            add("unsafe_catalogue_path", "Enabled catalogue asset has an unsafe relative path.", str(path))
            continue
        used_paths.add(path)
        entry = by_path.get(path)
        if entry is None:
            add("rights_evidence_missing", "Enabled catalogue asset has no rights registry entry.", path)
            continue
        required = ("rights_holder", "licence_id", "evidence_ref", "status",
                    "valid_from", "valid_until", "permitted_uses", "territories")
        missing = [key for key in required if not entry.get(key)]
        if missing:
            add("rights_fields_missing", "Rights entry is missing required fields: " + ", ".join(missing), path)
            continue
        if entry["status"] != "active":
            add("rights_not_active", "Rights entry is not marked active.", path)
        try:
            starts = date.fromisoformat(entry["valid_from"])
            ends = date.fromisoformat(entry["valid_until"])
            if starts > ends:
                raise ValueError
        except (TypeError, ValueError):
            add("rights_dates_invalid", "Rights validity dates are invalid or reversed.", path)
            continue
        if today < starts:
            add("rights_not_yet_valid", "Broadcast rights are not yet valid.", path)
        if today > ends:
            add("rights_expired", "Broadcast rights have expired.", path)
        uses = entry["permitted_uses"]
        territories = entry["territories"]
        if not isinstance(uses, list) or "broadcast" not in uses:
            add("broadcast_use_not_permitted", "Rights do not explicitly permit broadcast use.", path)
        if not isinstance(territories, list) or territory not in territories:
            add("territory_not_covered", f"Rights do not explicitly cover territory {territory}.", path)
        checked.append({"kind": asset["kind"], "id": asset["id"], "path": path,
                        "licence_id": str(entry["licence_id"])[:120]})

    for path in sorted(set(by_path) - used_paths):
        findings.append({"severity": "warning", "code": "unreferenced_rights_entry",
                         "detail": "Rights entry is not referenced by an enabled catalogue asset.",
                         "path": path[:500]})

    errors = sum(item["severity"] == "error" for item in findings)
    warnings = sum(item["severity"] == "warning" for item in findings)
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": today.isoformat(),
        "territory": territory,
        "ok": errors == 0,
        "summary": {"enabled_assets": len(catalogue), "assets_with_rights_records": len(checked),
                    "errors": errors, "warnings": warnings},
        "checked_assets": checked,
        "findings": findings,
        "limitations": [
            "This is a metadata and policy gate, not legal advice or independent licence verification.",
            "Evidence references are identifiers only; this tool does not fetch or validate external documents.",
            "Rights for territories other than the requested territory are not assessed.",
            "Disabled catalogue assets are not checked until enabled.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--territory", default="IN")
    parser.add_argument("--as-of", help="Override audit date (YYYY-MM-DD) for controlled reviews")
    parser.add_argument("--json-out")
    args = parser.parse_args()
    try:
        audit_date = date.fromisoformat(args.as_of) if args.as_of else None
        report = audit_rights(Path(args.database), Path(args.registry),
                              territory=args.territory, as_of=audit_date)
    except (OSError, ValueError) as exc:
        print(f"Media rights audit failed: {exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
