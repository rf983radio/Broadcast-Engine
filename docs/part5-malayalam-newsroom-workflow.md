# Part 5 — Practical Malayalam Newsroom Workflow

**Purpose:** a repeatable, low-friction workflow for collecting candidate facts, checking them, writing original Malayalam bulletins and handing reviewed audio to the existing governance registry. This is an operator workflow, not an automated news service.

## Current implementation boundary

The repository already contains the Part 5 SQLite governance registry in `engine/content_governance.py`, the local administration CLI `ops/content_governance_admin.py`, the fail-closed catalogue audit, source-candidate register and the Part 4 pre-decoder governance check. The registry records source identity review, reuse/broadcast basis, source timestamps, evidence references and SHA-256, Malayalam-script checks, duplicate URL/headline checks, corrections, editor/audio-reviewer separation, expiry and rights eligibility.

It does **not** fetch news feeds or web pages, independently verify factual claims, generate Malayalam scripts from articles, provide a TTS engine, or prove the spoken language of an audio file. Do not describe it as a fully automated newsroom. The JSON Schema linked below is an operator worksheet contract; it is not a database/API payload and cannot confer approval.

## 1. Collect candidate information without copying articles

1. Start with the candidate publishers in [the Part 5 source register](part5-news-source-register.md): Kerala I&PRD/Keralam News, KSDMA, IMD Met Centre Thiruvananthapuram and Kerala Police.
2. Treat each entry as a research lead only. An operator opens the publisher's own HTTPS page, confirms the exact issuing office and page, and records the canonical URL, byline/issuing office, original publication/issue time, retrieval time and an evidence reference plus SHA-256.
3. Store evidence snapshots and any permission documents in a private RF983-controlled evidence directory. Do not commit snapshots, licences, credentials or personal data to GitHub.
4. Record only facts needed for verification and an original RF983 summary. Do not copy full articles, photographs, video, radio/TV audio or another broadcaster's script.
5. If a page is unavailable, redirected unexpectedly, changed, missing a timestamp or cannot be authenticated, mark it unavailable/unknown and hold the story. Never fill gaps from search snippets or memory.

The source register is not an allowlist until a reviewer has checked source identity, intended use, attribution, restrictions and review expiry in the live registry. An official statement establishes what the named authority said; it does not independently prove every assertion in that statement.

## 2. Verify at claim level

For every proposed factual statement, create a separate claim entry in `ops/schemas/malayalam-news-intake.schema.json`:

- Record the exact claim in plain language and link it to one or more source IDs/evidence references.
- Mark a primary-source claim as `primary_source_confirmed` only when the evidence directly supports that the authority issued the statement. Preserve attribution in the Malayalam script.
- For consequential claims (public safety, deaths/injuries, allegations, elections, health, finance or rapidly changing events), seek independent corroboration from a second credible source where practicable. If unavailable, attribute narrowly or hold.
- Record disagreements as `conflicting`; do not average, silently choose a side or convert estimates into exact facts.
- Names, locations, dates, quantities, quotations, causal claims and translations require explicit checks. A quotation must be exact, necessary and legally reviewed for use.
- Unsupported, stale, anonymous, forwarded, social-only or unattributed claims are excluded. A correction supersedes the old item; preserve both records and withdraw stale queued versions.

The worksheet stores provenance supplied by the operator. A digest proves file identity after capture, not that the source is true.

## 3. Draft the Malayalam bulletin

Write an original Malayalam script from verified facts, not a translated/copy-pasted article. Keep attribution adjacent to the claim. Distinguish confirmed facts, official statements, allegations, estimates and uncertainty in the wording. Do not invent transitions that imply unverified causation.

Suggested 10-minute rundown (adapt to story importance; do not pad with unverified material):

| Segment | Target |
|---|---:|
| Station news identification and date/time | 0:20 |
| Lead stories | 2:30 |
| Kerala/local and public-service updates | 2:00 |
| India/national and other verified updates | 2:00 |
| Weather/official alerts, only if current | 1:00 |
| Brief recap and sign-off | 0:30 |
| Natural pauses / pronunciation / timing allowance | 1:40 |
| **Total** | **10:00** |

These are editorial planning targets, not a generated script. If verified material cannot responsibly fill ten minutes, do not pad or repeat. Mark the bulletin not ready and let the station's approved scheduling/fallback policy decide what happens; never fabricate news to satisfy the clock.

## 4. Audio production and TTS

No TTS provider, model, Malayalam voice, licence or runtime integration is configured by this workflow. Use a human Malayalam voice recording unless and until RF983 selects and validates a lawful, practical TTS engine and voice.

If TTS is later introduced, require documented commercial/broadcast usage rights for the engine and voice, pronunciation tests for Malayalam names/places, no voice impersonation, reproducible engine/voice/version metadata, local audio output, and human listening/edit approval. TTS output remains `produced_unreviewed` until a separate reviewer passes it. A script or generated file is not evidence of accurate pronunciation or factual correctness.

For either human or TTS audio, store the final file in the controlled media root, hash it, verify it with FFprobe/full decode, listen to the complete bulletin, check levels/silence/clipping and ensure the spoken content matches the approved script. The existing Part 5 registry requires a registered news audio asset and a separate audio reviewer.

## 5. Rights, review and release state

Do not confuse permission to read a source with permission to reproduce, adapt, record or broadcast it. For every source and every audio/script asset, record a specific reuse basis and rights evidence covering linear radio and online simulcast as applicable, India territory, term, attribution and restrictions. If permission or legal basis is uncertain, use the source only as a lead to independently verified facts and obtain editorial/legal review; do not reproduce protected expression.

Recommended human hand-off states:

- **Candidate:** source captured; no verification claim.
- **Needs verification:** claim ledger incomplete, conflicting or stale.
- **Editorial review:** Malayalam script prepared; editor checks facts, attribution, language and fairness.
- **Audio review:** recorded/TTS asset exists; independent reviewer listens to the entire file.
- **Release ready:** source/evidence, claim checks, reuse basis, rights, editor, independent audio reviewer, exact asset hash and 600-second duration all pass. This label is still not permission to start a broadcast.
- **Rejected / withdrawn:** do not schedule or play; preserve audit and correction history.

Use the existing `register-source`, `create-news`, `approve-news`, `withdraw-news` and `audit` commands. The database remains authoritative; the worksheet does not replace those records.

## 6. Part 4 / Part 6 hand-off

- Create the Part 5 news item and audio asset only after evidence and rights checks.
- Confirm `language=ml`, exact file hash/path, current India linear-radio rights, source review expiry, editorial approval and separate audio review.
- The Part 4 gate checks the selected item before decoder handoff. Part 6 owns the :00/:30 Asia/Kolkata schedule and ten-minute slot. Part 4 owns song-safe handoff: news waits for the current song to end.
- The bulletin must be exactly 600 seconds and align with the half-hour slot contract. A failed/late/unapproved bulletin must not be forced into playout.
- Do not change schedule rows from this newsroom workflow and do not create a second encoder/player.

## 7. Routine work minimisation

Batch source checks at the start of a newsroom shift; reuse a source identity review only until its recorded expiry; retain evidence references and hashes so unchanged material need not be recaptured; compare new headlines/URLs against existing stories before drafting; use a reusable Malayalam rundown; and prepare candidate scripts ahead of the next slot. Recheck rapidly changing alerts immediately before release. Automation may validate fields, timestamps, hashes, duplicates and expiry, but humans remain responsible for source authenticity, claim meaning, editorial judgement, rights interpretation and listening review.

## 8. Safe failure behaviour

| Condition | Required action |
|---|---|
| Source unreachable / page changed | Hold; record unavailable; retry later |
| Missing or timezone-naive source timestamp | Hold; do not invent a timestamp |
| Conflicting reports | Mark conflict; attribute or exclude |
| Rights/reuse unclear | No reproduction or broadcast |
| Malayalam script check fails | Return to editor |
| Duplicate story | Update/correct existing item; do not rebroadcast as new |
| TTS/audio absent or unreviewed | Not release-ready |
| Audio duration not exactly 600 seconds | Reject for the 10-minute slot |
| Source/rights/asset expires or is withdrawn | Fail closed; cancel queued use |
| No eligible bulletin at slot | Do not fabricate; Part 6/4 follow their approved no-news/music continuity policy |

## Validation and limitations

Validate the worksheet JSON with a Draft 2020-12 JSON Schema validator. The schema checks shape and field formats only; it cannot verify cross-references, facts, licences, Malayalam meaning or approvals. The existing SQLite registry and release audit remain authoritative.

No live source fetching, RSS polling, scraping, article reproduction, TTS, approval, scheduling or publication is performed by this documentation/schema addition. It does not establish any source or media rights.