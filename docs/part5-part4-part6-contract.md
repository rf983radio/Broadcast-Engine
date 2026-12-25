# Part 5 ↔ Part 4 ↔ Part 6 Integration Contract

**Status:** proposed contract for implementation and joint review. Existing engine behaviour is distinguished from proposed additions. Do not treat this document as proof that every field or endpoint is implemented.

## System boundary

- Part 5 owns content governance, rights/evidence decisions, Malayalam editorial approval, playlist policy and schedule intent.
- Part 4 owns automation decisions, the single continuous audio pipeline, encoding/publishing, runtime health and operator control API.
- Part 6 consumes operational/content status and provides approved operator/administration integration as its scope defines. Part 6 must not bypass Part 5 content gates or create a second publisher.
- Public website consumes public read-only status and the one configured listener stream. No operator token, source credentials, rights evidence or private news evidence is exposed publicly.

## Existing Part 4 interfaces (verified in current README/docs)

- Local operator API: versioned `/api/v2` routes, bearer-token protected.
- Catalogue: tracks, playlists, programmes, Malayalam news; SQLite-backed.
- Dry-run planner: `GET /api/v2/automation/next`; preview only, not a playback command.
- Public status: `GET /api/live`; deliberately allowlisted fields and independent listener verification.
- Media validation: path/extension/non-empty checks; optional FFprobe preflight/runtime check.
- Schedule model accepts news language `ml`; it trusts the operator-supplied label and does not recognise spoken language.
- Current README states no crossfade, no distributed single-publisher enforcement, and production requires real-host/listener validation.

## Canonical content eligibility envelope (proposed)

Every item presented for scheduling should carry:
```json
{
  "asset_id": "stable-id",
  "asset_type": "music|news|continuity",
  "language": "BCP-47-or-ml",
  "media_path": "relative/path.ext",
  "duration_ms": 0,
  "sha256": "hex",
  "metadata_revision": "revision-id",
  "rights": {
    "status": "approved",
    "rights_record_id": "rights-id",
    "use": "linear-radio-and-online-simulcast",
    "territory": "IN",
    "valid_from": "RFC3339",
    "valid_until": "RFC3339"
  },
  "editorial": {
    "status": "approved",
    "reviewer_id": "operator-id",
    "reviewed_at": "RFC3339"
  }
}
```
The values above are illustrative schema, not actual approvals. Do not use a sample record as a production asset.

## Required enforcement

1. Part 5's content registry is the source of truth for rights and editorial decisions.
2. Part 4 must receive only a production-eligible set or independently revalidate an eligibility token/record before playout. A UI-only filter is insufficient.
3. Rights expiry/revocation must invalidate eligibility before the next item starts; queued items are rechecked at the playout boundary.
4. File hash must match the approved record; changed bytes trigger quarantine/re-review.
5. News must have `language=ml`, Malayalam script/editor review and human audio review. A metadata label alone is not sufficient.
6. No schedule planner may turn a preview into playback without an explicit, authenticated, audited control path.
7. Exactly one process owns the public encoder/mount. Part 6 integrations must call Part 4's control plane, never spawn a second encoder.
8. Public status may expose only approved public fields; never rights documents, evidence URLs, private scripts, operator identity or secrets.

## Proposed event envelope

For local event/audit integration, use JSON objects with:
- `event_id` (unique), `event_type`, `occurred_at` (RFC3339 UTC), `producer`, `schema_version`, `correlation_id`, `entity_id`, `revision`, `payload`.
- Events are append-only; corrections create new events referencing the prior event. Do not overwrite evidence history.
- Consumers must be idempotent by `event_id`; reject unknown major schema versions; tolerate additive optional fields.
- No external hosted webhook is required or permitted for runtime. Use local authenticated API or local durable event storage.

Suggested event types: `asset.ingested`, `asset.quarantined`, `rights.approved`, `rights.revoked`, `playlist.approved`, `news.editorially_approved`, `news.corrected`, `schedule.published`, `playout.started`, `playout.skipped`, `listener.verification_changed`.

## API contract proposals for joint review

Do not implement these routes under an existing path until Part 4/6 owners agree on schemas and auth:
- `GET /api/v2/content/eligibility?asset_id=...` — operator-only eligibility decision with reason codes.
- `POST /api/v2/content/eligibility/batch` — bounded batch check for playlist preflight.
- `GET /api/v2/content/rights/expiring?within_days=...` — operator-only rights review queue.
- `POST /api/v2/schedules/publish` — authenticated, idempotent schedule revision publication.
- `GET /api/v2/content/events?after=...` — authenticated cursor-based event feed.
These are proposals, not currently verified endpoints. Existing `/api/v2` authentication and audit conventions should be reused. Never expose write endpoints to public browser CORS.

## Failure semantics

Fail closed for missing/invalid rights, territory mismatch, expired/revoked rights, hash mismatch, missing evidence, unknown news language, unapproved editorial state, malformed timestamps or unavailable eligibility service. Return stable machine-readable reason codes; do not silently drop a reason. If all candidates are rejected, select approved continuity or report offline. No automatic relaxation of rights/news gates.

## Part 6 acceptance tests

- Cannot create or publish a production schedule containing pending, expired, revoked or territory-mismatched media.
- Cannot schedule news with non-`ml` language or missing Malayalam editorial/audio review.
- Cannot replay a duplicate event or publish an older schedule revision over a newer one.
- Rights revocation invalidates queued content before playout.
- Public API never returns private rights/evidence/editorial fields.
- Part 6 operator actions are authenticated, least-privilege and audited.
- Simulated Part 4 outage does not create a parallel publisher; UI reports degraded/offline.

## Open integration decisions

Part 4/6 owners must confirm: exact content database ownership, whether rights tables live in Part 4 SQLite or a separate local Part 5 database, event transport (same-process library vs local authenticated API), stable IDs, schema versioning, schedule revision semantics, and the Part 6 operator role model. Until resolved, Part 5 records remain authoritative and no unreviewed integration writes production records.
