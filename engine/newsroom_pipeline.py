"""Part 7 editorial bulletin package validation.

The newsroom is deliberately evidence-led: this module consumes operator-
prepared story IDs, claim checks, an original Malayalam script and a rendered
audio file. It never scrapes, invents stories, synthesises speech or approves
content. Part 5 remains the source of truth for rights and story approval.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from content_governance import ContentGovernanceStore
from newsroom import (
    NewsroomError,
    probe_audio,
    validate_bulletin_slot,
    validate_malayalam_script,
)

IST = ZoneInfo("Asia/Kolkata")
FRESHNESS_LIMITS = {
    "emergency": timedelta(minutes=30),
    "urgent": timedelta(hours=2),
    "standard": timedelta(hours=24),
    "background": timedelta(days=7),
}
ENTITY_KINDS = {"name", "place", "number", "date"}


class BulletinError(ValueError):
    """A bulletin package is incomplete, stale, contradictory or unapproved."""


@dataclass(frozen=True)
class BulletinValidation:
    ok: bool
    bulletin_id: str
    story_ids: tuple[str, ...]
    source_attributions: tuple[str, ...]
    script_sha256: str
    audio_sha256: str
    audio_duration_seconds: float
    scheduled_start: str
    scheduled_end: str
    validated_at: str
    blockers: tuple[str, ...] = ()


def _timestamp(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, AttributeError) as exc:
        raise BulletinError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise BulletinError(f"{field} must include a timezone offset")
    return parsed.astimezone(timezone.utc)


def _required_text(value: Any, field: str, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise BulletinError(f"{field} must be non-empty text up to {limit} characters")
    return value.strip()


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_bulletin_package(
    governance: ContentGovernanceStore,
    media_root: str | Path,
    package: dict,
    *,
    at: str | None = None,
) -> BulletinValidation:
    """Validate a complete, already-produced 10-minute Malayalam bulletin.

    Required package keys:
      bulletin_id, story_ids, script_ml, audio_path, scheduled_start,
      scheduled_end, editor, audio_reviewer, claim_checks, freshness_classes,
      entity_check_complete, entity_checks.
    Each claim check must identify its source story IDs and a named checker.
    High-risk claims additionally require a separate high-risk reviewer.
    """
    if not isinstance(package, dict):
        raise BulletinError("package must be a JSON object")
    bulletin_id = _required_text(package.get("bulletin_id"), "bulletin_id", 128)
    story_ids = package.get("story_ids")
    if not isinstance(story_ids, list) or not story_ids or any(
        not isinstance(item, str) or not item.strip() for item in story_ids
    ):
        raise BulletinError("story_ids must be a non-empty list of story IDs")
    if len(story_ids) != len(set(story_ids)):
        raise BulletinError("story_ids contains duplicates")
    script = _required_text(package.get("script_ml"), "script_ml", 30000)
    try:
        validate_malayalam_script(script)
    except NewsroomError as exc:
        raise BulletinError(str(exc)) from exc
    editor = _required_text(package.get("editor"), "editor", 128)
    audio_reviewer = _required_text(package.get("audio_reviewer"), "audio_reviewer", 128)
    if editor.casefold() == audio_reviewer.casefold():
        raise BulletinError("editor and audio_reviewer must be different people")
    checked_at = _timestamp(at, "at") if at else datetime.now(timezone.utc)
    start_raw = _required_text(package.get("scheduled_start"), "scheduled_start", 64)
    end_raw = _required_text(package.get("scheduled_end"), "scheduled_end", 64)
    try:
        start, end = validate_bulletin_slot(start_raw, end_raw)
    except NewsroomError as exc:
        raise BulletinError(str(exc)) from exc
    if checked_at > end.astimezone(timezone.utc):
        raise BulletinError("bulletin slot has already ended")
    playout_at = max(checked_at, start.astimezone(timezone.utc))

    root = Path(media_root).resolve()
    audio_value = _required_text(package.get("audio_path"), "audio_path", 1000)
    audio_path = (root / audio_value).resolve()
    try:
        audio_path.relative_to(root)
    except ValueError as exc:
        raise BulletinError("audio_path must remain inside the configured media root") from exc
    try:
        report = probe_audio(audio_path)
    except NewsroomError as exc:
        raise BulletinError(str(exc)) from exc

    freshness = package.get("freshness_classes")
    if not isinstance(freshness, dict) or set(freshness) != set(story_ids):
        raise BulletinError("freshness_classes must specify exactly one class for every story")
    claims = package.get("claim_checks")
    if not isinstance(claims, list) or not claims:
        raise BulletinError("claim_checks must include the checked factual claims")
    if package.get("entity_check_complete") is not True:
        raise BulletinError("editor must attest that all names, places, numbers and dates in the script were checked")
    entity_checks = package.get("entity_checks")
    if not isinstance(entity_checks, list):
        raise BulletinError("entity_checks must be a list, even when no entities occur")
    for index, entity in enumerate(entity_checks):
        if not isinstance(entity, dict):
            raise BulletinError(f"entity_checks[{index}] must be an object")
        if entity.get("kind") not in ENTITY_KINDS:
            raise BulletinError(f"entity_checks[{index}].kind must be name, place, number or date")
        _required_text(entity.get("value"), f"entity_checks[{index}].value", 500)
        sources = entity.get("source_story_ids")
        if (not isinstance(sources, list) or not sources or
                any(not isinstance(source_id, str) for source_id in sources) or
                not set(sources).issubset(set(story_ids))):
            raise BulletinError(f"entity_checks[{index}] must map to included source stories")
        _required_text(entity.get("checked_by"), f"entity_checks[{index}].checked_by", 128)
        entity_time = _timestamp(entity.get("checked_at"), f"entity_checks[{index}].checked_at")
        if entity_time > checked_at:
            raise BulletinError(f"entity_checks[{index}] was checked after bulletin validation time")
        if entity.get("verified") is not True:
            raise BulletinError(f"entity_checks[{index}] is not explicitly verified")
    claim_ids: set[str] = set()
    claim_subject_values: dict[str, set[str]] = {}
    high_risk_reviewers: set[str] = set()
    for index, claim in enumerate(claims):
        if not isinstance(claim, dict):
            raise BulletinError(f"claim_checks[{index}] must be an object")
        claim_id = _required_text(claim.get("claim_id"), f"claim_checks[{index}].claim_id", 128)
        if claim_id in claim_ids:
            raise BulletinError("claim_checks contains duplicate claim IDs")
        claim_ids.add(claim_id)
        _required_text(claim.get("summary_ml"), f"claim_checks[{index}].summary_ml", 1000)
        sources = claim.get("source_story_ids")
        if not isinstance(sources, list) or not sources or not set(sources).issubset(set(story_ids)):
            raise BulletinError(f"claim {claim_id} must map to one or more included source stories")
        checker = _required_text(claim.get("checked_by"), f"claim {claim_id} checked_by", 128)
        checked_time = _timestamp(claim.get("checked_at"), f"claim {claim_id} checked_at")
        if checked_time > checked_at:
            raise BulletinError(f"claim {claim_id} was checked after bulletin validation time")
        if claim.get("verified") is not True:
            raise BulletinError(f"claim {claim_id} is not explicitly marked verified")
        subject_key = claim.get("subject_key")
        value = claim.get("value")
        if subject_key is not None or value is not None:
            subject = _required_text(subject_key, f"claim {claim_id} subject_key", 200).casefold()
            normalized_value = _required_text(str(value), f"claim {claim_id} value", 500).casefold()
            claim_subject_values.setdefault(subject, set()).add(normalized_value)
        if claim.get("high_risk") is True:
            reviewer = _required_text(claim.get("high_risk_reviewer"), f"claim {claim_id} high_risk_reviewer", 128)
            if reviewer.casefold() in {editor.casefold(), audio_reviewer.casefold(), checker.casefold()}:
                raise BulletinError(f"high-risk reviewer for {claim_id} must be independent of editor, audio reviewer and fact checker")
            high_risk_reviewers.add(reviewer)
        elif claim.get("high_risk") not in (False, None):
            raise BulletinError(f"claim {claim_id} high_risk must be boolean")
    conflicts = [key for key, values in claim_subject_values.items() if len(values) > 1]
    if conflicts:
        raise BulletinError("conflicting claims detected for subject_key(s): " + ", ".join(sorted(conflicts)))

    attributions: list[str] = []
    for story_id in story_ids:
        freshness_class = freshness[story_id]
        if not isinstance(freshness_class, str) or freshness_class not in FRESHNESS_LIMITS:
            raise BulletinError(f"unsupported freshness class for story {story_id}")
        eligibility = governance.news_eligibility(
            story_id, territory="IN", at=playout_at.isoformat(),
            check_schedule=False, update_asset_state=False,
        )
        if not eligibility.eligible:
            raise BulletinError(
                f"story {story_id} is not Part 5 eligible: {','.join(eligibility.reason_codes)}"
            )
        with governance._connect() as db:
            row = db.execute("""SELECT n.source_published_at,n.retrieved_at,n.source_url,
                s.publisher,s.attribution,s.review_expires_at,s.enabled,s.canonical_domain
                FROM news_items n JOIN news_sources s ON s.source_id=n.source_id
                WHERE n.news_id=?""", (story_id,)).fetchone()
        if not row:
            raise BulletinError(f"story {story_id} has no source provenance record")
        published = _timestamp(row["source_published_at"], f"story {story_id} source_published_at")
        retrieved = _timestamp(row["retrieved_at"], f"story {story_id} retrieved_at")
        if published > retrieved or retrieved > checked_at:
            raise BulletinError(f"story {story_id} has inconsistent source timestamps")
        if playout_at - published > FRESHNESS_LIMITS[freshness_class]:
            raise BulletinError(f"story {story_id} is stale for freshness class {freshness_class}")
        if not row["enabled"] or playout_at >= _timestamp(row["review_expires_at"], "source review expiry"):
            raise BulletinError(f"story {story_id} source review is disabled or expired")
        source_host = urlsplit(row["source_url"]).hostname
        if not source_host or source_host.lower() != row["canonical_domain"].lower():
            raise BulletinError(f"story {story_id} source URL does not exactly match its registered domain")
        publisher = _required_text(row["publisher"], f"story {story_id} publisher", 300)
        attribution = row["attribution"].strip() or publisher
        attributions.append(f"{publisher} — {attribution}")

    # Every claim must have a distinct human verification record; the package
    # is a reviewed editorial artifact, not a model-generated fact assertion.
    if not claims:
        raise BulletinError("no verified claims are available")
    return BulletinValidation(
        True, bulletin_id, tuple(story_ids), tuple(dict.fromkeys(attributions)),
        _sha256_text(script), _sha256_file(audio_path), report.duration_seconds,
        start.astimezone(IST).isoformat(), end.astimezone(IST).isoformat(),
        checked_at.isoformat(), (),
    )


def validation_to_json(result: BulletinValidation) -> str:
    return json.dumps(asdict(result), ensure_ascii=False, sort_keys=True, indent=2)
