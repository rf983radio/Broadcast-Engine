#!/usr/bin/env python3
"""Read-only verification of RF983 content evidence bytes and source permissions."""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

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



def _record_identifier(value: object, field: str) -> str:
    """Require stable, bounded text identifiers before building evidence labels."""
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > 128
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError(field + "_invalid")
    return value


def _open_directory_path(path: Path) -> int:
    """Open every directory component without following symbolic links."""
    if not path.is_absolute():
        raise ValueError("evidence_path_must_be_absolute")
    if (os.name != "posix" or os.open not in os.supports_dir_fd
            or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW")):
        raise ValueError("evidence_secure_open_unavailable")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            if component in {"", ".", ".."}:
                raise ValueError("evidence_path_component_unsafe")
            try:
                info = os.stat(component, dir_fd=descriptor, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                    raise ValueError("evidence_path_component_unsafe")
                next_descriptor = os.open(component, flags, dir_fd=descriptor)
            except OSError as exc:
                raise ValueError("evidence_path_component_unsafe") from exc
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _root(path: str | Path) -> Path:
    raw = Path(os.path.abspath(Path(path).expanduser()))
    descriptor = _open_directory_path(raw)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("evidence_root_not_directory")
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("evidence_root_permissions_unsafe")
    finally:
        os.close(descriptor)
    return raw


def _safe_file(root: Path, reference: str, limit: int, include_bytes: bool = False):
    if not isinstance(reference, str) or not reference.strip() or "\\" in reference:
        raise ValueError("evidence_reference_invalid")
    rel = PurePosixPath(reference)
    if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts) or not rel.parts:
        raise ValueError("evidence_reference_unsafe_path")

    directory_fd = _open_directory_path(root)
    descriptor = None
    try:
        root_info = os.fstat(directory_fd)
        if (not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.geteuid()
                or stat.S_IMODE(root_info.st_mode) & 0o077):
            raise ValueError("evidence_root_permissions_unsafe")
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        for part in rel.parts[:-1]:
            try:
                info = os.stat(part, dir_fd=directory_fd, follow_symlinks=False)
            except OSError as exc:
                raise ValueError("evidence_file_missing") from exc
            if stat.S_ISLNK(info.st_mode):
                raise ValueError("evidence_symlink_forbidden")
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("evidence_path_component_not_directory")
            try:
                next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
            except OSError as exc:
                # O_NOFOLLOW|O_DIRECTORY can report ENOTDIR rather than ELOOP
                # when an attacker swaps a checked directory for a symlink.
                # Never retry this open without O_NOFOLLOW or fall back to a
                # path-based open: the descriptor-relative parent is the trust boundary.
                # Re-inspect without following it so the race is classified
                # consistently while still failing closed if it disappeared.
                try:
                    current = os.stat(part, dir_fd=directory_fd, follow_symlinks=False)
                except OSError:
                    raise ValueError("evidence_path_component_unsafe") from exc
                if stat.S_ISLNK(current.st_mode):
                    raise ValueError("evidence_symlink_forbidden") from exc
                raise ValueError("evidence_path_component_unsafe") from exc
            os.close(directory_fd)
            directory_fd = next_fd
            parent_info = os.fstat(directory_fd)
            if (parent_info.st_uid != os.geteuid()
                    or stat.S_IMODE(parent_info.st_mode) & 0o077):
                raise ValueError("evidence_directory_permissions_unsafe")

        leaf = rel.parts[-1]
        try:
            leaf_info = os.stat(leaf, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise ValueError("evidence_file_missing") from exc
        if stat.S_ISLNK(leaf_info.st_mode):
            raise ValueError("evidence_symlink_forbidden")
        descriptor = os.open(
            leaf, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
            dir_fd=directory_fd,
        )
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("evidence_not_regular_file")
        if before.st_nlink != 1:
            raise ValueError("evidence_hardlink_forbidden")
        if before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077:
            raise ValueError("evidence_file_permissions_unsafe")
        if before.st_size <= 0 or before.st_size > limit:
            raise ValueError("evidence_size_out_of_bounds")

        digest = hashlib.sha256()
        collected = bytearray() if include_bytes else None
        total = 0
        while True:
            chunk = os.read(descriptor, min(1024 * 1024, limit + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("evidence_size_out_of_bounds")
            digest.update(chunk)
            if collected is not None:
                collected.extend(chunk)
        after = os.fstat(descriptor)
        before_state = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                        before.st_ctime_ns, before.st_nlink, before.st_uid, before.st_mode)
        after_state = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                       after.st_ctime_ns, after.st_nlink, after.st_uid, after.st_mode)
        if before_state != after_state or total != before.st_size:
            raise ValueError("evidence_changed_during_hash")
        return (digest.hexdigest(), total, bytes(collected)) if collected is not None else (digest.hexdigest(), total)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError("evidence_symlink_forbidden") from exc
        raise ValueError("evidence_file_unreadable") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory_fd)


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
                or manifest.get("schema_version") != 2 or not isinstance(manifest.get("sources"), list)):
            raise ValueError("source_permissions_manifest_schema_invalid")
        db = _db_connect(Path(database))
        try:
            required = {
                "content_rights": {"rights_id", "asset_id", "evidence_ref", "evidence_sha256", "status"},
                "news_items": {"news_id", "evidence_ref", "evidence_sha256"},
                "news_sources": {"source_id", "publisher", "canonical_domain", "official_url", "reuse_basis", "reviewer", "identity_verified", "reviewed_at", "review_expires_at", "enabled"},
            }
            for table, columns in required.items():
                actual = {row[1] for row in db.execute("PRAGMA table_info(" + table + ")")}
                if not columns.issubset(actual):
                    raise ValueError("governance_schema_unavailable:" + table)
            rights = db.execute("SELECT rights_id,asset_id,evidence_ref,evidence_sha256,status FROM content_rights ORDER BY rights_id").fetchall()
            news = db.execute("SELECT news_id,source_id,source_url,evidence_ref,evidence_sha256 FROM news_items ORDER BY news_id").fetchall()
            sources = db.execute("SELECT source_id,publisher,canonical_domain,official_url,reuse_basis,reviewer,identity_verified,reviewed_at,review_expires_at,enabled FROM news_sources WHERE enabled=1 ORDER BY source_id").fetchall()
        finally:
            db.close()

        # Validate database record identities before using them in labels, sets,
        # or source lookups. Malformed SQLite values must yield a controlled NO_GO.
        rights_ids = set()
        for row in rights:
            rights_id = _record_identifier(row["rights_id"], "rights_record_id")
            _record_identifier(row["asset_id"], "rights_asset_id")
            if rights_id in rights_ids:
                raise ValueError("rights_record_id_duplicate")
            rights_ids.add(rights_id)

        news_ids = set()
        for row in news:
            news_id = _record_identifier(row["news_id"], "news_record_id")
            _record_identifier(row["source_id"], "news_source_reference_id")
            if news_id in news_ids:
                raise ValueError("news_record_id_duplicate")
            news_ids.add(news_id)

        enabled_ids = set()
        for row in sources:
            source_id = _record_identifier(row["source_id"], "news_source_id")
            if source_id in enabled_ids:
                raise ValueError("news_source_id_duplicate")
            enabled_ids.add(source_id)

        results = []
        for row in rights:
            results.append(_verify_reference(root, row["evidence_ref"], row["evidence_sha256"], "rights:" + row["rights_id"]))
        for row in news:
            results.append(_verify_reference(root, row["evidence_ref"], row["evidence_sha256"], "news:" + row["news_id"]))
        manifest_sources = {}
        for item in manifest["sources"]:
            if not isinstance(item, dict) or set(item) != {"source_id", "publisher", "canonical_domain", "official_url", "reuse_basis", "evidence_ref", "evidence_sha256", "reviewer", "reviewed_at", "valid_until"}:
                raise ValueError("source_permission_entry_schema_invalid")
            source_id = _record_identifier(item["source_id"], "source_permission_source_id")
            if source_id in manifest_sources:
                raise ValueError("source_permission_source_id_invalid_or_duplicate")
            for field in ("publisher", "canonical_domain", "official_url", "reuse_basis", "reviewer"):
                if not isinstance(item[field], str) or not item[field].strip():
                    raise ValueError("source_permission_" + field + "_missing")
            if item["canonical_domain"] != item["canonical_domain"].strip().lower().rstrip("."):
                raise ValueError("source_permission_canonical_domain_not_normalized")
            domain_label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
            if not re.fullmatch(domain_label + r"(?:\." + domain_label + r")+", item["canonical_domain"]):
                raise ValueError("source_permission_canonical_domain_invalid")
            try:
                official = urlsplit(item["official_url"])
                official_host = official.hostname.lower().rstrip(".") if official.hostname else ""
                official_port = official.port
            except ValueError as exc:
                raise ValueError("source_permission_official_url_invalid") from exc
            if (official.scheme != "https" or official_host != item["canonical_domain"]
                    or official.username is not None or official.password is not None
                    or official.query or official.fragment or official_port not in (None, 443)):
                raise ValueError("source_permission_official_url_invalid")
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
        for news_row in news:
            source_item = manifest_sources.get(news_row["source_id"])
            if source_item is None:
                results.append({
                    "entity": "news:" + news_row["news_id"], "ok": False,
                    "reason": "news_source_not_enabled_or_permission_reviewed",
                })
                continue
            try:
                news_url = urlsplit(news_row["source_url"])
                news_host = news_url.hostname.lower().rstrip(".") if news_url.hostname else ""
                news_port = news_url.port
            except (AttributeError, TypeError, ValueError):
                news_host, news_port, news_url = "", None, None
            source_domain = source_item["canonical_domain"]
            if (news_url is None or news_url.scheme != "https"
                    or not (news_host == source_domain or news_host.endswith("." + source_domain))
                    or news_url.username is not None or news_url.password is not None
                    or news_port not in (None, 443)):
                results.append({
                    "entity": "news:" + news_row["news_id"], "ok": False,
                    "reason": "news_source_url_outside_reviewed_domain",
                })

        for row in sources:
            item = manifest_sources[row["source_id"]]
            if row["identity_verified"] != 1:
                results.append({"entity": "source:" + row["source_id"], "ok": False, "reason": "source_identity_not_verified"})
                continue
            identity_fields = ("publisher", "official_url", "reuse_basis", "reviewer")
            mismatched = [field for field in identity_fields if item[field] != row[field]]
            if item["canonical_domain"] != str(row["canonical_domain"]).strip().lower().rstrip("."):
                mismatched.append("canonical_domain")
            if mismatched:
                results.append({
                    "entity": "source:" + row["source_id"], "ok": False,
                    "reason": "source_permission_identity_mismatch",
                    "fields": mismatched,
                })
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
