#!/usr/bin/env python3
"""Read-only verification of RF983 content evidence bytes and source permissions."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote

MAX_EVIDENCE_BYTES = 50 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024


def _timestamp(value: str, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(field + "_timestamp_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(field + "_timestamp_invalid") from exc
    if parsed.tzinfo is None:
        raise ValueError(field + "_timestamp_timezone_missing")
    return parsed.astimezone(timezone.utc)


def _root(path: str | Path) -> Path:
    raw = Path(path).expanduser()
    if any(part.is_symlink() for part in (raw, *raw.parents)):
        raise ValueError("evidence_root_symlink")
    try:
        info = raw.lstat()
    except OSError as exc:
        raise ValueError("evidence_root_unavailable") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("evidence_root_not_directory")
    if (hasattr(os, "geteuid") and info.st_uid != os.geteuid()) or info.st_mode & 0o077:
        raise ValueError("evidence_root_permissions_unsafe")
    return raw.resolve(strict=True)


def _safe_file(root: Path, reference: str, limit: int, include_bytes: bool = False):
    if not isinstance(reference, str) or not reference.strip() or "\\" in reference:
        raise ValueError("evidence_reference_invalid")
    rel = PurePosixPath(reference)
    if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
        raise ValueError("evidence_reference_unsafe_path")
    candidate = root
    for index, part in enumerate(rel.parts):
        candidate = candidate / part
        try:
            info = candidate.lstat()
        except OSError as exc:
            raise ValueError("evidence_file_missing") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("evidence_symlink_forbidden")
        if index < len(rel.parts) - 1:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("evidence_path_component_not_directory")
            if (hasattr(os, "geteuid") and info.st_uid != os.geteuid()) or info.st_mode & 0o077:
                raise ValueError("evidence_directory_permissions_unsafe")
        elif not stat.S_ISREG(info.st_mode):
            raise ValueError("evidence_not_regular_file")
        elif (hasattr(os, "geteuid") and info.st_uid != os.geteuid()) or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError("evidence_file_permissions_unsafe")
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(candidate, flags)
    except OSError as exc:
        raise ValueError("evidence_file_unreadable") from exc
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence_not_regular_file")
        if ((hasattr(os, "geteuid") and before.st_uid != os.geteuid())
                or before.st_mode & 0o077 or before.st_nlink != 1):
            raise ValueError("evidence_file_permissions_unsafe")
        if before.st_size <= 0 or before.st_size > limit:
            raise ValueError("evidence_size_out_of_bounds")
        digest = hashlib.sha256()
        collected = bytearray() if include_bytes else None
        total = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("evidence_size_out_of_bounds")
            digest.update(chunk)
            if collected is not None:
                collected.extend(chunk)
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError("evidence_changed_during_hash")
        return (digest.hexdigest(), total, bytes(collected)) if collected is not None else (digest.hexdigest(), total)
    finally:
        os.close(fd)


def _db_connect(database: Path):
    if database.is_symlink() or not database.is_file():
        raise ValueError("governance_database_missing_or_unsafe")
    uri = "file:" + quote(str(database.resolve())) + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def _verify_reference(root: Path, reference: str, expected: str, entity: str) -> dict:
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        return {"entity": entity, "ok": False, "reason": "evidence_digest_malformed"}
    try:
        actual, size = _safe_file(root, reference, MAX_EVIDENCE_BYTES)
    except ValueError as exc:
        return {"entity": entity, "ok": False, "reason": str(exc)}
    if actual.lower() != expected.lower():
        return {"entity": entity, "ok": False, "reason": "evidence_sha256_mismatch"}
    return {"entity": entity, "ok": True, "bytes": size, "sha256": actual}


def run_preflight(database: str | Path, evidence_root: str | Path,
                  source_permissions_manifest: str = "source-permissions.json",
                  at: str | None = None) -> dict:
    """Verify recorded rights/news evidence files and enabled-source permission proof."""
    try:
        checked_at = _timestamp(at, "at") if at else datetime.now(timezone.utc)
        root = _root(evidence_root)
        manifest_hash, manifest_size, manifest_bytes = _safe_file(
            root, source_permissions_manifest, MAX_MANIFEST_BYTES, include_bytes=True)
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        if (not isinstance(manifest, dict) or set(manifest) != {"schema_version", "sources"}
                or manifest.get("schema_version") != 1 or not isinstance(manifest.get("sources"), list)):
            raise ValueError("source_permissions_manifest_schema_invalid")
        db = _db_connect(Path(database))
        try:
            required = {
                "content_rights": {"rights_id", "asset_id", "evidence_ref", "evidence_sha256", "status"},
                "news_items": {"news_id", "evidence_ref", "evidence_sha256"},
                "news_sources": {"source_id", "publisher", "identity_verified", "reviewed_at", "review_expires_at", "enabled"},
            }
            for table, columns in required.items():
                actual = {row[1] for row in db.execute("PRAGMA table_info(" + table + ")")}
                if not columns.issubset(actual):
                    raise ValueError("governance_schema_unavailable:" + table)
            rights = db.execute("SELECT rights_id,asset_id,evidence_ref,evidence_sha256,status FROM content_rights ORDER BY rights_id").fetchall()
            news = db.execute("SELECT news_id,evidence_ref,evidence_sha256 FROM news_items ORDER BY news_id").fetchall()
            sources = db.execute("SELECT source_id,publisher,identity_verified,reviewed_at,review_expires_at,enabled FROM news_sources WHERE enabled=1 ORDER BY source_id").fetchall()
        finally:
            db.close()
        results = []
        for row in rights:
            results.append(_verify_reference(root, row["evidence_ref"], row["evidence_sha256"], "rights:" + row["rights_id"]))
        for row in news:
            results.append(_verify_reference(root, row["evidence_ref"], row["evidence_sha256"], "news:" + row["news_id"]))
        manifest_sources = {}
        for item in manifest["sources"]:
            if not isinstance(item, dict) or set(item) != {"source_id", "evidence_ref", "evidence_sha256", "reviewer", "reviewed_at", "valid_until"}:
                raise ValueError("source_permission_entry_schema_invalid")
            source_id = item["source_id"]
            if not isinstance(source_id, str) or not source_id.strip() or source_id in manifest_sources:
                raise ValueError("source_permission_source_id_invalid_or_duplicate")
            if not isinstance(item["reviewer"], str) or not item["reviewer"].strip():
                raise ValueError("source_permission_reviewer_missing")
            reviewed_at = _timestamp(item["reviewed_at"], "source_reviewed_at")
            valid_until = _timestamp(item["valid_until"], "source_permission_valid_until")
            if reviewed_at > checked_at or valid_until <= checked_at or valid_until <= reviewed_at:
                raise ValueError("source_permission_not_current")
            manifest_sources[source_id] = item
        enabled_ids = {row["source_id"] for row in sources}
        if set(manifest_sources) != enabled_ids:
            missing = sorted(enabled_ids - set(manifest_sources))
            extra = sorted(set(manifest_sources) - enabled_ids)
            raise ValueError("source_permission_manifest_coverage_mismatch:missing=" + ",".join(missing) + ";extra=" + ",".join(extra))
        for row in sources:
            item = manifest_sources[row["source_id"]]
            if row["identity_verified"] != 1:
                results.append({"entity": "source:" + row["source_id"], "ok": False, "reason": "source_identity_not_verified"})
                continue
            db_reviewed = _timestamp(row["reviewed_at"], "source_reviewed_at")
            manifest_reviewed = _timestamp(item["reviewed_at"], "source_reviewed_at")
            if db_reviewed != manifest_reviewed:
                results.append({"entity": "source:" + row["source_id"], "ok": False, "reason": "source_permission_review_timestamp_mismatch"})
                continue
            db_expiry = _timestamp(row["review_expires_at"], "source_review_expiry")
            manifest_expiry = _timestamp(item["valid_until"], "source_permission_valid_until")
            if db_expiry != manifest_expiry:
                results.append({"entity": "source:" + row["source_id"], "ok": False, "reason": "source_permission_expiry_mismatch"})
                continue
            results.append(_verify_reference(root, item["evidence_ref"], item["evidence_sha256"], "source:" + row["source_id"]))
        failures = [item for item in results if not item["ok"]]
        return {
            "ok": not failures, "checked_at": checked_at.isoformat(),
            "evidence_root": str(root), "source_permissions_manifest": source_permissions_manifest,
            "source_permissions_manifest_sha256": manifest_hash, "source_permissions_manifest_bytes": manifest_size,
            "counts": {"rights_records": len(rights), "news_records": len(news), "enabled_sources": len(sources), "evidence_files_checked": len(results)},
            "checks": results, "failures": failures,
            "limitations": [
                "SHA-256 confirms the checked bytes match the recorded digest; it does not establish authenticity or legal sufficiency.",
                "Source identity, permission scope, reviewer identity and editorial accuracy remain human decisions.",
                "The evidence root and manifest must be protected by RF983 host permissions and independent backups.",
                "This read-only check never starts playout and never authorises broadcasting."
            ],
            "broadcast_authorized": False
        }
    except (OSError, sqlite3.Error, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": str(exc) if isinstance(exc, ValueError) else type(exc).__name__,
                "broadcast_authorized": False, "failures": [{"reason": str(exc)}]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--evidence-root", required=True)
    parser.add_argument("--source-permissions-manifest", default="source-permissions.json")
    parser.add_argument("--at", help="Timezone-aware ISO timestamp for controlled tests only")
    args = parser.parse_args()
    report = run_preflight(args.database, args.evidence_root, args.source_permissions_manifest, args.at)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
