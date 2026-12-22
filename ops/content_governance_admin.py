#!/usr/bin/env python3
"""Local operator CLI for RF983 Part 5 content approvals.

Run only on the RF983-controlled host under an authorised operator account.
The CLI records operator-supplied evidence; it does not verify legal documents
or independently approve news facts.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from content_governance import ContentGovernanceStore, GovernanceError


def _csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--media-root", required=True)
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("register-asset")
    p.add_argument("--asset-type", choices=["music", "news", "continuity"], required=True)
    p.add_argument("--media-path", required=True)
    p.add_argument("--metadata-json", default="{}")
    p.add_argument("--actor", required=True)
    p.add_argument("--asset-id")

    p = commands.add_parser("add-rights")
    for name in ("asset-id", "rights-holder", "evidence-ref", "evidence-sha256",
                 "valid-from", "valid-until", "reviewer"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--uses", required=True, help="Comma-separated: linear_radio,online_simulcast,on_demand,promotion")
    p.add_argument("--territories", required=True, help="Comma-separated ISO alpha-2 codes")
    p.add_argument("--status", choices=["pending", "approved", "rejected", "expired", "revoked", "needs_review"], default="pending")
    p.add_argument("--restrictions", default="")
    p.add_argument("--rights-id")

    p = commands.add_parser("register-source")
    for name in ("publisher", "official-url", "source-type", "reuse-basis", "reviewer", "review-expires-at"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--identity-verified", choices=["yes", "no"], required=True)
    p.add_argument("--attribution", default="")
    p.add_argument("--source-id")

    p = commands.add_parser("create-news")
    for name in ("asset-id", "headline-ml", "script-ml", "source-id", "source-url",
                 "retrieved-at", "evidence-ref", "evidence-sha256"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--source-published-at")
    p.add_argument("--correction-of")
    p.add_argument("--news-id")

    p = commands.add_parser("approve-news")
    for name in ("news-id", "editor", "audio-reviewer", "scheduled-start", "scheduled-end"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--expires-at")

    p = commands.add_parser("withdraw-news")
    for name in ("news-id", "actor", "reason"):
        p.add_argument("--" + name, required=True)

    p = commands.add_parser("set-rights-status")
    for name in ("rights-id", "status", "actor"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--status", choices=["pending", "approved", "rejected", "expired", "revoked", "needs_review"],
                   dest="rights_status", required=True)

    p = commands.add_parser("audit")
    p.add_argument("--territory", default="IN")
    p.add_argument("--at")

    return parser


def run(args: argparse.Namespace) -> dict:
    store = ContentGovernanceStore(args.database, args.media_root)
    if args.command == "register-asset":
        metadata = json.loads(args.metadata_json)
        if not isinstance(metadata, dict):
            raise GovernanceError("metadata-json must be a JSON object")
        return store.register_asset(args.asset_type, args.media_path, metadata, args.actor, args.asset_id)
    if args.command == "add-rights":
        rights_id = store.add_rights(
            args.asset_id, args.rights_holder, args.evidence_ref, args.evidence_sha256,
            _csv(args.uses), _csv(args.territories), args.valid_from, args.valid_until,
            args.reviewer, status=args.status, restrictions=args.restrictions, rights_id=args.rights_id,
        )
        return {"rights_id": rights_id, "status": args.status}
    if args.command == "register-source":
        source_id = store.register_news_source(
            args.publisher, args.official_url, args.source_type,
            args.identity_verified == "yes", args.reuse_basis, args.reviewer,
            args.review_expires_at, args.attribution, args.source_id,
        )
        return {"source_id": source_id, "identity_verified": args.identity_verified == "yes"}
    if args.command == "create-news":
        news_id = store.create_news_candidate(
            args.asset_id, args.headline_ml, args.script_ml, args.source_id,
            args.source_url, args.retrieved_at, args.evidence_ref, args.evidence_sha256,
            args.source_published_at, args.correction_of, args.news_id,
        )
        return {"news_id": news_id, "status": "pending"}
    if args.command == "approve-news":
        store.approve_news(args.news_id, args.editor, args.audio_reviewer,
                           args.scheduled_start, args.scheduled_end, args.expires_at)
        return {"news_id": args.news_id, "status": "approved"}
    if args.command == "withdraw-news":
        store.withdraw_news(args.news_id, args.actor, args.reason)
        return {"news_id": args.news_id, "status": "withdrawn"}
    if args.command == "set-rights-status":
        store.set_rights_status(args.rights_id, args.rights_status, args.actor)
        return {"rights_id": args.rights_id, "status": args.rights_status}
    if args.command == "audit":
        return store.audit_catalogue(args.territory, args.at)
    raise GovernanceError("unsupported command")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = run(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__,
                          "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "audit":
        return 0 if result.get("ok") is True else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
