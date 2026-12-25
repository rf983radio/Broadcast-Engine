# RF983 Newsroom — source intake and editorial hand-off protocol

**Purpose:** A consistent human-operated intake process for Part 7. This document does not authorize a source, create a Part 5 record, fetch a feed, or publish a story.

## 1. Intake states

Use these labels in the newsroom's private work tracker. They are workflow labels, not Part 5 database states.

1. **RECEIVED** — source material captured; not yet trusted.
2. **IDENTITY_CHECK** — publisher and exact domain checked against the Part 5 source registry.
3. **EVIDENCE_CAPTURED** — original page or document, timestamps and digest recorded.
4. **FACT_CHECK** — each proposed claim compared with the source and, where appropriate, independent primary evidence.
5. **RIGHTS_REVIEW** — reuse basis and attribution reviewed under Part 5 policy.
6. **EDITOR_REVIEW** — relevance, context, wording, balance and Malayalam script approved by an editor.
7. **AUDIO_REVIEW** — final rendered audio independently reviewed.
8. **PART5_APPROVED** — exact story/audio record has passed the authoritative Part 5 workflow.
9. **SCHEDULED** — exact approved Part 5 news_id is linked to a valid Part 4 slot.
10. **WITHDRAWN / EXPIRED / REJECTED** — never eligible for broadcast until the authoritative workflow permits a new review.

Do not skip states because a deadline is approaching. Part 5 remains authoritative; this tracker must never override it.

## 2. Minimum evidence record

For each source item, preserve privately:
- Exact canonical source URL and registered publisher/domain.
- Page title and publisher name as displayed by the source.
- Original publication/update timestamp with timezone, if supplied.
- Retrieval timestamp in UTC and IST.
- Evidence file location in approved storage and SHA-256 digest.
- Whether the page is a primary authority, direct statement, or secondary report.
- Exact claim(s) supported, with relevant page/section reference.
- Corrections, retractions, conflicting reports and follow-up checks.
- Reuse/rights basis and required attribution.
- Reviewer identity and review timestamp.

A URL alone is not evidence that a claim is true. A search snippet, social repost, screenshot without provenance, or AI-generated summary is not a substitute for the source document.

## 3. Claim-level review

Break a story into atomic claims. For each claim:
- State exactly what the broadcast script intends to say.
- Link the claim to the evidence record and source story.
- Mark verified only after a human checks the original source.
- Record checker and timezone-aware timestamp.
- Identify uncertainty and preserve qualifiers such as “reported”, “according to”, or “not yet confirmed”.
- Record a conflicting value rather than silently selecting one.
- Do not infer cause, blame, identity, casualty figures, or operational details that the source does not establish.
- If the source is unclear, contradictory or updated, hold the claim and seek an authoritative clarification.

For transport disruptions or safety notices, prioritise the issuing railway/agency or other responsible authority. Distinguish official confirmation from media reporting and clearly time-stamp information that can change.

## 4. Freshness and correction control

Use the Part 7 freshness classes conservatively:
- Emergency: 30 minutes
- Urgent: 2 hours
- Standard: 24 hours
- Background: 7 days

These are maximum review windows, not permission to broadcast old material. Recheck time-sensitive notices immediately before the slot. A correction, withdrawal, new official notice or material conflict invalidates the earlier review until a human rechecks it.

## 5. Editorial and rights controls

- Never copy a full article into the script. Write an original, concise Malayalam summary and attribute the source.
- Do not assume publicly accessible means freely reusable.
- Do not use material whose reuse basis is unknown or disallowed.
- Do not expose private contact details, personal data or unverified allegations.
- High-risk claims require the independent reviewer specified by Part 7. If that reviewer is unavailable, omit the claim or hold the bulletin.
- A source being registered does not automatically make every item from that source suitable or approved.

## 6. Hand-off to Part 5 and Part 7

This protocol is a human intake worksheet only. Operators must enter evidence using the actual installed Part 5 interface/CLI and follow its current prompts and validations. Do not invent database columns, API routes or approval commands from this document.

After Part 5 returns the exact approved story/audio ID:
1. Include that exact ID in the Part 7 bulletin package.
2. Run the Part 7 package validator against the configured Part 5 database and media root.
3. Complete human editorial and full audio sign-off.
4. Schedule through the existing Part 4 route using the same exact Part 5 news_id.
5. Confirm 600-second duration, :00/:30 IST start and no duplicate enabled slot.
6. Preserve the validation result and sign-off in the private release record.

## 7. Stop conditions

Hold the item if the publisher identity is unverified, evidence cannot be retrieved, timestamps are missing or ambiguous, source review is expired, reuse basis is unclear, a material claim conflicts, the story is withdrawn, the facts cannot be checked, or the final audio differs from the reviewed script.

When in doubt, omit the story. Approved music/fallback is preferable to unsupported news.
