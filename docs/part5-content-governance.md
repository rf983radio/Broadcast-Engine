# Part 5 — Content Governance and Broadcasting Operations

**Status:** proposed operating contract; not production approval.  
**Launch target:** 26 December 2026.  
**Timezone:** Asia/Kolkata (IST) for station schedules; persist timestamps with explicit offsets/UTC.

## Non-negotiable release gates

- No live broadcast until Parts 1–6, content rights, host security, stream decoding, and operational approval are signed off.
- The station intro is part of the owner-approved fixed schedule at :00, :15, :30 and :45 in Asia/Kolkata. It is a separately rights-gated station asset, not a news item or an unscheduled fallback. Part 6 owns its clock/priority decision and Part 4 owns playout; Part 5 must not prohibit recurring intro playback.
- Music may be multilingual. News output and news scripts must be Malayalam only.
- No media enters production playout without a recorded rights decision covering the actual station, use, territory, term, and platform.
- No news item is aired as verified without an attributable source, evidence record, editorial review, and publication timestamp.
- A source being publicly accessible does not grant republication, adaptation, recording, or broadcast rights.
- RF983 runtime remains on infrastructure RF983 owns or directly controls. GitHub is development infrastructure, never a runtime dependency.

## Music library model

Use a stable, opaque `track_id`; never identify a track by filename alone. Store media under a controlled library root and reference a normalized relative path.

Required metadata:
- `track_id`, title, primary artist, optional album, language (BCP-47 where known), genre, subgenre, release year/date (optional), duration_ms, explicit-content flag, clean/edit flag, mood/energy tags (optional), ISRC (optional), file_sha256, codec/container/sample rate/channels, ingest timestamp, active/quarantine state.
- Preserve original filename and source/ingest provenance separately from the canonical path.
- Multiple language/genre tags may be represented as normalized relations; do not overload one free-text field.
- Missing or uncertain metadata is marked unknown, not guessed.

Suggested layout:
```text
/var/lib/rf983/
  media/
    music/<language>/<genre>/<track_id>.<ext>
    news/ml/<yyyy>/<mm>/<bulletin_id>.<ext>
    continuity/<approved_asset_id>.<ext>
    quarantine/<ingest_batch_id>/
  data/
    rf983.sqlite3
    rights/
    evidence/
    reports/
```
Keep database, rights/evidence records and media on persistent RF983-controlled storage. Back up metadata and media separately and verify both. Quarantine is never scanned as playout-eligible.

## Rights and territory gate

A rights record must include:
- `rights_id`, asset/track ID, rights holder/licensor, evidence reference and evidence hash;
- permitted use (linear radio broadcast, simulcast/online streaming, on-demand/replay, promo/clip as distinct rights);
- permitted territory/country list, start/end dates, platforms, attribution/credit requirements, editing restrictions, reporting/royalty obligations;
- approval status, reviewer, reviewed_at, and next_review_at.

Statuses: `pending`, `approved`, `rejected`, `expired`, `revoked`, `needs_review`. Only `approved` records with current dates, matching territory and matching use may be eligible. Unknown territory or rights terms fail closed. Do not infer a blanket licence from a purchase, subscription, public URL, Creative Commons label, or a rights-holder's silence. Preserve the actual licence and its conditions.

**Production eligibility predicate:** file integrity passes AND metadata passes AND editorial policy passes AND rights status is approved AND use/territory/date match AND operator approval is current. Any missing field means ineligible.

## Ingest and validation workflow

1. Receive file and provenance; calculate SHA-256; retain source evidence.
2. Place file in quarantine, never directly in the production media root.
3. Run extension/path/size checks and FFprobe integrity inspection.
4. Review metadata, language, explicit-content/clean status and editorial suitability.
5. Obtain and verify rights evidence; record territory, use, term and restrictions.
6. Run duplicate detection by exact hash, then metadata similarity for human review.
7. Require a second-person/operator approval for production activation.
8. Move/copy the approved file into the controlled production library; record immutable ingest event.
9. Periodically re-check rights expiry/revocation and file integrity. Expired/revoked assets are automatically excluded.

## Rotation and playlist policy

- Playlists are ordered, versioned, and have an owner, intended programme/daypart, language/genre targets, effective dates, and approval state.
- A playlist may mix languages and genres. Each track remains individually rights-gated.
- Rotation considers programme fit, language/genre quotas, artist/track cooldown, recent history, explicit-content rules and rights eligibility.
- Never weaken rights or editorial gates to fill a slot. If no eligible track exists, choose approved continuity material or enter the documented fallback state.
- Repetition controls should be configurable: track cooldown, artist cooldown, album cooldown, daily play cap, and optional language/genre share bounds. Report when constraints cannot be met.
- A deterministic tie-break/seed and decision reason should be logged for reproducibility.
- Playlist generation is a proposal until validated and approved; changes must be versioned and auditable.

## Malayalam-only news workflow

### Source registry

Maintain a reviewed source registry. Each source entry needs publisher/organisation, canonical domain, official channel/feed URL, source type, authenticity verification method, permitted reuse/broadcast basis, attribution requirements, access date, reviewer, and review expiry. The registry is an operational allowlist, not a claim that every item on the source is true or licensed.

Potential primary-source categories to evaluate (not pre-approved):
- Government of Kerala and district administration official releases.
- Government of India ministry/department releases and PIB releases.
- IMD official bulletins for weather.
- Election Commission of India / Kerala Chief Electoral Officer for election notices.
- Kerala Police, disaster-management authorities and other relevant public agencies for their own notices.
- Direct statements and press releases from named organisations, attributed as such.

Do not treat news aggregators, social posts, forwarded messages, anonymous tips, search snippets, or AI-generated summaries as authoritative by themselves. A primary source can verify that an organisation issued a statement; it does not independently prove every claim in that statement. For independent reporting, require at least two credible, independent sources where practicable and flag unresolved discrepancies.

### Editorial process

1. Collect candidate item with source URL/document, publisher, author/byline if available, publication timestamp, retrieval timestamp and evidence snapshot/hash.
2. Confirm source identity against the allowlist and assess whether the source permits the intended broadcast use. If reuse rights are unclear, seek permission or do not reproduce; factual reporting/quotation must be reviewed under applicable law by the station.
3. Extract facts and distinguish confirmed facts, attributed claims, allegations, estimates and unknowns.
4. Verify names, places, dates, numbers and quotations against evidence. Corroborate material claims independently where possible.
5. Draft in Malayalam. Do not translate an English source and call it Malayalam verification; a Malayalam-speaking editor must review script and pronunciation.
6. Run language/script checks and human review. Reject non-Malayalam narration, mixed-language scripts, machine translation artefacts, unsupported claims and unclear attribution. Proper names and unavoidable borrowed terms require editor approval.
7. Detect duplicates by normalized headline, source URL, entity/topic and similarity; update an existing story rather than rebroadcasting it as new.
8. Record original publication time and RF983 editorial/recording time separately. Never rewrite source timestamps.
9. Approve, schedule, publish, expire/correct or withdraw with a complete audit trail.
10. If a material error is found, stop queued repeats, issue a clearly labelled correction in Malayalam, preserve the original and correction record, and document the reason.

### News record

Required fields: `news_id`, Malayalam headline/script, audio asset ID (if prerecorded), `language=ml`, source registry IDs, evidence references, source publication timestamp, retrieved_at, editorially_verified_at, scheduled_start/end with timezone, status, editor/reviewer, rights/reuse decision, duplicate_group_id, correction_of, expires_at and content hash.

A language label is not proof of spoken language. The current engine's `ml` field is operator-supplied; audio-language verification is not implemented. Therefore Malayalam-only news requires human listening/editorial sign-off before scheduling.

## News scheduling and playout

- News has priority over a due station intro and the normal music/programme rotation only when its item is approved, within its scheduled window, unexpired and rights-cleared.
- The approved news clock is station-local :00 and :30, with a 600-second target. Part 6 owns this schedule; Part 5 supplies only eligible bulletins.
- News never interrupts an active song. The scheduler waits until the song reaches its normal media boundary.
- If news becomes due during an intro, Part 4/6 may perform the approved intro-only pre-emption at a safe decoder/PCM boundary. The interrupted intro is not recorded as completed and is reconsidered after the bulletin. This must not truncate music or programme songs.
- If news and intro are due together, news plays first; the intro follows the bulletin. Missed intro slots coalesce and do not queue repeated jingles.
- Do not interrupt a news bulletin with another bulletin unless an operator explicitly marks an emergency override.
- On completion, return to the currently active programme playlist at the next safe media boundary.
- Expired, withdrawn, unverified, non-Malayalam or rights-unclear items must not play.
- Store schedule timestamps with timezone; use Asia/Kolkata for station-facing schedules and UTC for interoperable event storage.
- Record planned start, actual start, actual end, skipped reason, source references and playback confirmation.

## Daily operating workflow

**Before the day:** review programme grid, schedule conflicts, playlist versions, rights expiry report, news queue and fallback assets. Confirm there is no unapproved content.

**Before each shift:** verify engine health, disk space, media preflight, time synchronisation, current schedule, encoder/Icecast status and independent listener decoder. Check that public ON AIR state is based on independent decoded listener audio, not merely local process status.

**During shift:** monitor current item, schedule transitions, audio level/silence/clipping incidents, listener verification, news expiry/corrections and operator audit events. Do not manually bypass rights or news gates.

**After shift:** reconcile scheduled vs actual playback, skipped/failed items, news evidence and corrections, rights changes, incidents and backups. Export a dated report.

## Emergency and fallback procedures

- If no eligible content exists, use only a pre-approved, rights-cleared continuity asset. Do not use an unlicensed loop, station intro, or arbitrary track.
- If continuity is unavailable, fail to a clearly reported silent/offline state and alert the operator; never fabricate a live status.
- For a rights complaint or revocation: immediately quarantine/disable the affected asset and queued playlist entries, preserve evidence, log the action, and obtain legal/editorial review before reactivation.
- For a news correction: cancel pending repeats, preserve source evidence, publish a Malayalam correction only after editor approval, and update the item status.
- For encoder/listener failure: follow Part 4 recovery runbook; show offline/degraded until independent listener audio is verified. Do not launch a second publisher.
- For suspected compromised media or metadata: stop eligibility, quarantine the batch, retain hashes/logs and review before restore.
- Emergency alerts must come from a verified competent authority or clearly attributed source; no unverified rumour is broadcast as fact.

## Reporting

Daily report: total scheduled/played/skipped items; language/genre distribution; artist/track repeats; rights failures/expiries; news source/evidence coverage; duplicate and correction counts; audio incidents; local-vs-listener health; operator actions; backup/preflight result. Do not collect listener identities for this report.

## Approval record

This document defines process, not legal advice or a licence. Before production, station management must approve the rights policy, source registry, editorial policy, territory, schedule, fallback assets and named operators. Record sign-off, date and evidence in the release checklist.
