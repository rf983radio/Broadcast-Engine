#!/usr/bin/env python3
"""Read-only report for expiring RF983 content rights and newsroom reviews."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _timestamp(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid_{field}_timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"timezone_missing_{field}_timestamp")
    return parsed.astimezone(timezone.utc)


def build_report(database: str | Path, within_days: int = 14,
                 at: str | None = None) -> dict:
    """Inspect existing governance tables without creating or changing anything."""
    if isinstance(within_days, bool) or not isinstance(within_days, int) or not 0 <= within_days <= 365:
        return {"ok": False, "error": "within_days_must_be_between_0_and_365"}
    path = Path(database)
    if not path.is_file():
        return {"ok": False, "error": "database_missing"}

    try:
        now = _timestamp(at, "at") if at else datetime.now(timezone.utc)
        cutoff = now + timedelta(days=within_days)
        # mode=ro prevents accidental creation or mutation of production state.
        uri = path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.row_factory = sqlite3.Row
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            required = {"content_rights", "news_sources", "news_items"}
            if not required.issubset(tables):
                return {"ok": False, "error": "content_governance_schema_unavailable"}
            rights = db.execute("""
                SELECT rights_id, asset_id, valid_until
                FROM content_rights WHERE status='approved'
                ORDER BY valid_until, rights_id
            """).fetchall()
            sources = db.execute("""
                SELECT source_id, publisher, canonical_domain, review_expires_at
                FROM news_sources WHERE enabled=1
                ORDER BY review_expires_at, source_id
            """).fetchall()
            news = db.execute("""
                SELECT n.news_id, n.headline_ml, n.expires_at
                FROM news_items n
                JOIN news a ON a.id=n.news_id
                WHERE a.enabled=1 AND n.expires_at IS NOT NULL
                ORDER BY n.expires_at, n.news_id
            """).fetchall() if "news" in tables else []
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "error": "database_read_failed",
                "exception_type": type(exc).__name__}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    report = {"ok": True, "checked_at": now.isoformat(),
              "window_days": within_days, "cutoff": cutoff.isoformat(),
              "expired_rights": [], "expiring_rights": [],
              "expired_source_reviews": [], "expiring_source_reviews": [],
              "expired_news": [], "expiring_news": []}
    try:
        for row in rights:
            item = {"rights_id": row["rights_id"], "asset_id": row["asset_id"],
                    "valid_until": row["valid_until"]}
            expiry = _timestamp(row["valid_until"], "rights")
            if expiry <= now:
                report["expired_rights"].append(item)
            elif expiry <= cutoff:
                report["expiring_rights"].append(item)
        for row in sources:
            item = {"source_id": row["source_id"], "publisher": row["publisher"],
                    "canonical_domain": row["canonical_domain"],
                    "review_expires_at": row["review_expires_at"]}
            expiry = _timestamp(row["review_expires_at"], "source_review")
            if expiry <= now:
                report["expired_source_reviews"].append(item)
            elif expiry <= cutoff:
                report["expiring_source_reviews"].append(item)
        for row in news:
            item = {"news_id": row["news_id"], "headline_ml": row["headline_ml"],
                    "expires_at": row["expires_at"]}
            expiry = _timestamp(row["expires_at"], "news")
            if expiry <= now:
                report["expired_news"].append(item)
            elif expiry <= cutoff:
                report["expiring_news"].append(item)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    blocking = ("expired_rights", "expired_source_reviews", "expired_news")
    report["ok"] = not any(report[key] for key in blocking)
    report["counts"] = {key: len(report[key]) for key in (
        "expired_rights", "expiring_rights", "expired_source_reviews",
        "expiring_source_reviews", "expired_news", "expiring_news")}
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Existing Part 4/5 SQLite database")
    parser.add_argument("--within-days", type=int, default=14)
    parser.add_argument("--at", help="Timezone-aware ISO timestamp for controlled tests")
    args = parser.parse_args()
    result = build_report(args.database, args.within_days, args.at)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
