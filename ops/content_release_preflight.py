#!/usr/bin/env python3
"""Combine Part 5 governance and Part 6 music checks; never authorise broadcast."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from part5_launch_readiness import run_readiness
from music_library_report import build_report as build_music_library_report


def run_content_release_preflight(
    database: str | Path,
    media_root: str | Path,
    rights_registry: str | Path,
    evidence_root: str | Path,
    *,
    territory: str = "IN",
    within_days: int = 14,
    at: str | None = None,
    environ: dict[str, str] | None = None,
    source_permissions_manifest: str = "source-permissions.json",
    timeout: int = 180,
    max_files: int = 10000,
) -> dict:
    """Run both read-only gates against the same database, media and rights inputs.

    This is a content/music acceptance summary only. It does not check host,
    stream, listener, backup, failover or whole-project launch readiness.
    """
    db_path = Path(database).resolve()
    media_path = Path(media_root).resolve()
    rights_path = Path(rights_registry).resolve()
    evidence_path = Path(evidence_root).resolve()

    try:
        part5 = run_readiness(
            db_path,
            media_path,
            rights_path,
            territory=territory,
            within_days=within_days,
            at=at,
            environ=environ,
            evidence_root=evidence_path,
            source_permissions_manifest=source_permissions_manifest,
        )
    except Exception as exc:
        part5 = {
            "ok": False,
            "part5_ready": False,
            "broadcast_authorized": False,
            "error": "part5_readiness_unavailable",
            "exception_type": type(exc).__name__,
        }

    try:
        part6 = build_music_library_report(
            db_path,
            media_path,
            rights_path,
            territory=territory,
            timeout=timeout,
            max_files=max_files,
        )
    except Exception as exc:
        part6 = {
            "music_library_ready": False,
            "broadcast_authorized": False,
            "error": "part6_music_library_report_unavailable",
            "exception_type": type(exc).__name__,
        }

    part5_ok = part5.get("part5_ready") is True
    part6_ok = part6.get("music_library_ready") is True
    ok = part5_ok and part6_ok
    return {
        "schema_version": 1,
        "ok": ok,
        "content_release_ready": ok,
        "broadcast_authorized": False,
        "decision": (
            "CONTENT_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL"
            if ok else "BLOCKED_FIX_PART5_OR_PART6_FINDINGS"
        ),
        "inputs": {
            "database": str(db_path),
            "media_root": str(media_path),
            "rights_registry": str(rights_path),
            "evidence_root": str(evidence_path),
            "territory": territory.upper(),
        },
        "checks": {
            "part5_governance_and_news": part5,
            "part6_music_library": part6,
        },
        "limitations": [
            "This combines Part 5 and Part 6 content checks only; it is not whole-station launch approval.",
            "It does not verify production host configuration, DNS/TLS, public stream reachability, listener playback, load, backups, restore or failover.",
            "A passing rights registry check does not establish legal sufficiency; authorised human review of the underlying grant remains mandatory.",
            "The report is read-only and never changes catalogue records, playlists, runtime switches or playback state.",
            "broadcast_authorized is always false; production GO requires separate owner approval and all other part acceptance evidence.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--media-root", required=True)
    parser.add_argument("--rights-registry", required=True)
    parser.add_argument("--evidence-root", required=True)
    parser.add_argument("--source-permissions-manifest", default="source-permissions.json")
    parser.add_argument("--territory", default="IN")
    parser.add_argument("--within-days", type=int, default=14)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--max-files", type=int, default=10000)
    parser.add_argument("--at", help="Timezone-aware ISO timestamp for controlled tests")
    args = parser.parse_args()
    if args.within_days < 0 or args.timeout < 1 or args.max_files < 1:
        parser.error("within-days cannot be negative; timeout and max-files must be positive")
    report = run_content_release_preflight(
        args.database,
        args.media_root,
        args.rights_registry,
        args.evidence_root,
        territory=args.territory,
        within_days=args.within_days,
        at=args.at,
        source_permissions_manifest=args.source_permissions_manifest,
        timeout=args.timeout,
        max_files=args.max_files,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["content_release_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
