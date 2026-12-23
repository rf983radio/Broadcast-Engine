#!/usr/bin/env python3
"""Read-only Part 5 production readiness gate; never starts or authorises playout."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
OPS = ROOT / "ops"
for directory in (str(ENGINE), str(OPS)):
    if directory not in sys.path:
        sys.path.insert(0, directory)

from content_governance_expiry_report import build_report as build_expiry_report
from content_evidence_preflight import run_preflight as run_evidence_preflight
from content_governance_preflight import run_preflight
from media_rights import audit_rights
from news_cadence_audit import run_audit as run_news_cadence_audit

STATION_TIMEZONE = "Asia/Kolkata"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_at(value: str | None) -> tuple[datetime, date]:
    if value is None:
        now = datetime.now(timezone.utc)
    else:
        try:
            now = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("at_must_be_timezone_aware_iso8601") from exc
        if now.tzinfo is None:
            raise ValueError("at_must_be_timezone_aware_iso8601")
        now = now.astimezone(timezone.utc)
    return now, now.date()


def run_readiness(database: str | Path, media_root: str | Path,
                  rights_registry: str | Path, territory: str = "IN",
                  within_days: int = 14, at: str | None = None,
                  environ: dict[str, str] | None = None,
                  evidence_root: str | Path | None = None,
                  source_permissions_manifest: str = "source-permissions.json") -> dict:
    """Evaluate the three runtime safety switches and all Part 5 catalogue gates.

    All underlying audits are read-only. A passing result means only that the
    Part 5 checks passed at this instant; it is not whole-project launch approval.
    """
    env = os.environ if environ is None else environ
    db_path, media_path, rights_path = (
        Path(database).resolve(), Path(media_root).resolve(),
        Path(rights_registry).resolve()
    )
    try:
        checked_at, as_of = _parse_at(at)
    except ValueError as exc:
        return {"ok": False, "part5_ready": False, "error": str(exc),
                "broadcast_authorized": False}

    configured_registry = (env.get("RF983_MEDIA_RIGHTS_REGISTRY") or "").strip()
    configured_media_root = (env.get("RF983_MEDIA_ROOT") or "").strip()
    configured_territory = (env.get("RF983_MEDIA_RIGHTS_TERRITORY") or "IN").strip().upper()
    checks: dict[str, dict] = {}

    checks["runtime_media_rights_gate"] = {
        "ok": _truthy(env.get("RF983_REQUIRE_MEDIA_RIGHTS")),
        "detail": "RF983_REQUIRE_MEDIA_RIGHTS must be enabled on the runtime host."
    }
    checks["runtime_content_governance_gate"] = {
        "ok": _truthy(env.get("RF983_REQUIRE_CONTENT_GOVERNANCE")),
        "detail": "RF983_REQUIRE_CONTENT_GOVERNANCE must be enabled on the runtime host."
    }
    checks["runtime_media_probe_gate"] = {
        "ok": _truthy(env.get("RF983_REQUIRE_MEDIA_PROBE")),
        "detail": "RF983_REQUIRE_MEDIA_PROBE must be enabled on the runtime host."
    }
    checks["runtime_registry_path"] = {
        "ok": bool(configured_registry) and Path(configured_registry).resolve() == rights_path,
        "detail": "The rights registry argument must match RF983_MEDIA_RIGHTS_REGISTRY."
    }
    checks["runtime_media_root"] = {
        "ok": bool(configured_media_root) and Path(configured_media_root).resolve() == media_path,
        "detail": "The media root argument must match RF983_MEDIA_ROOT."
    }
    checks["runtime_territory"] = {
        "ok": bool(len(territory) == 2 and territory.isalpha()
                   and configured_territory == territory.upper()),
        "detail": "The configured runtime territory must match the requested two-letter territory."
    }

    try:
        rights = audit_rights(db_path, rights_path, territory=territory.upper(), as_of=as_of)
        rights_summary = rights.get("summary", {})
        checks["station_media_rights_audit"] = {
            "ok": bool(rights.get("ok")),
            "summary": rights_summary,
            "findings": rights.get("findings", [])
        }
        enabled_assets = rights_summary.get("enabled_assets")
        assets_with_rights = rights_summary.get("assets_with_rights_records")
        catalogue_is_populated_and_covered = (
            isinstance(enabled_assets, int) and not isinstance(enabled_assets, bool)
            and enabled_assets > 0
            and isinstance(assets_with_rights, int) and not isinstance(assets_with_rights, bool)
            and assets_with_rights == enabled_assets
        )
        checks["enabled_catalogue_coverage"] = {
            "ok": catalogue_is_populated_and_covered,
            "enabled_assets": enabled_assets,
            "assets_with_rights_records": assets_with_rights,
            "detail": (
                "At least one enabled catalogue asset must exist, and every enabled "
                "asset must have a rights record. An empty catalogue is not launch evidence."
            )
        }
    except Exception as exc:
        rights = {"ok": False, "error": type(exc).__name__}
        checks["station_media_rights_audit"] = {
            "ok": False, "error": "media_rights_audit_unavailable",
            "exception_type": type(exc).__name__
        }

    try:
        catalogue = run_preflight(db_path, media_path, territory.upper(), checked_at.isoformat())
        checks["part5_catalogue_preflight"] = catalogue
    except Exception as exc:
        catalogue = {"ok": False, "error": "content_governance_preflight_unavailable",
                     "exception_type": type(exc).__name__}
        checks["part5_catalogue_preflight"] = catalogue

    if evidence_root is None:
        checks["content_evidence_provenance"] = {
            "ok": False, "error": "content_evidence_root_required",
            "detail": "A protected local evidence root and source-permissions manifest are required."
        }
    else:
        try:
            evidence = run_evidence_preflight(db_path, evidence_root,
                                              source_permissions_manifest, checked_at.isoformat())
            checks["content_evidence_provenance"] = evidence
        except Exception as exc:
            checks["content_evidence_provenance"] = {
                "ok": False, "error": "content_evidence_preflight_unavailable",
                "exception_type": type(exc).__name__
            }

    cadence_from = env.get("RF983_NEWS_CADENCE_FROM")
    cadence_to = env.get("RF983_NEWS_CADENCE_TO")
    cadence_timezone = env.get("RF983_NEWS_CADENCE_TIMEZONE", STATION_TIMEZONE)
    if (
        not isinstance(cadence_from, str) or not cadence_from.strip()
        or not isinstance(cadence_to, str) or not cadence_to.strip()
        or not isinstance(cadence_timezone, str) or cadence_timezone.strip() != STATION_TIMEZONE
    ):
        checks["malayalam_news_cadence"] = {
            "ok": False,
            "error": (
                "news_cadence_timezone_must_be_asia_kolkata"
                if isinstance(cadence_timezone, str) and cadence_timezone.strip() != STATION_TIMEZONE
                else "news_cadence_window_required"
            ),
            "detail": (
                "RF983 Malayalam news cadence must use the approved Asia/Kolkata station timezone."
                if isinstance(cadence_timezone, str) and cadence_timezone.strip() != STATION_TIMEZONE
                else "Set the exact timezone-aware RF983_NEWS_CADENCE_FROM and RF983_NEWS_CADENCE_TO launch window."
            ),
        }
    else:
        try:
            cadence = run_news_cadence_audit(
                db_path, cadence_from.strip(), cadence_to.strip(), cadence_timezone.strip()
            )
            checks["malayalam_news_cadence"] = cadence
        except Exception as exc:
            checks["malayalam_news_cadence"] = {
                "ok": False,
                "error": "news_cadence_audit_unavailable",
                "exception_type": type(exc).__name__,
            }

    try:
        expiry = build_expiry_report(db_path, within_days, checked_at.isoformat())
        checks["rights_news_expiry_watch"] = expiry
    except Exception as exc:
        expiry = {"ok": False, "error": "expiry_watch_unavailable",
                  "exception_type": type(exc).__name__}
        checks["rights_news_expiry_watch"] = expiry

    ok = all(bool(item.get("ok")) for item in checks.values())
    return {
        "ok": ok,
        "part5_ready": ok,
        "broadcast_authorized": False,
        "checked_at": checked_at.isoformat(),
        "territory": territory.upper(),
        "database": str(db_path),
        "media_root": str(media_path),
        "checks": checks,
        "decision": (
            "PART5_CHECKS_PASSED_REQUIRES_WHOLE_PROJECT_APPROVAL"
            if ok else "BLOCKED_FIX_FAILED_CHECKS"
        ),
        "limitations": [
            "This is a read-only Part 5 check, not whole-project launch approval.",
            "It does not start playout, contact Icecast, or verify public listener audio.",
            "It cannot independently establish the legal validity of licence or source evidence.",
            "Malayalam editorial and audio review remain human responsibilities.",
            "Parts 1, 2, 3, 4 and 6 and the target-host/listener checks must pass separately."
        ]
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--media-root", required=True)
    parser.add_argument("--rights-registry", required=True)
    parser.add_argument("--evidence-root", required=True,
                        help="Private RF983 directory containing hash-verified licence/news/source evidence")
    parser.add_argument("--source-permissions-manifest", default="source-permissions.json")
    parser.add_argument("--territory", default="IN")
    parser.add_argument("--within-days", type=int, default=14)
    parser.add_argument("--at", help="Timezone-aware ISO timestamp for controlled tests only")
    args = parser.parse_args()
    report = run_readiness(args.database, args.media_root, args.rights_registry,
                           args.territory, args.within_days, args.at,
                           evidence_root=args.evidence_root,
                           source_permissions_manifest=args.source_permissions_manifest)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("part5_ready") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
