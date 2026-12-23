# Part 5 — Test Plan and Release Gates

**Status:** acceptance specification. Tests described here are required; this document does not claim they have been implemented or passed.

## Test layers

### Unit tests
- File path traversal, missing/empty files, unsupported extensions, hash calculation and hash mismatch.
- Metadata required fields, normalized language tags, unknown values and invalid durations.
- Rights status, start/end boundaries, territory matching, use/platform matching, expiry and revocation.
- Playlist language/genre quotas, track/artist/album cooldown, daily caps and deterministic selection.
- Malayalam script checks, empty/mixed-script input, duplicate normalization, timestamp parsing and correction linkage.
- News source registry expiry and evidence completeness.
- Idempotent event handling and schema-version rejection.

### Integration tests
- Part 5 eligibility decision is enforced by Part 4 at the actual playout boundary, not only in the UI.
- FFprobe failure, timeout, corrupt media, and hash mismatch all prevent playback.
- Rights revoked after schedule publication but before playback prevents start.
- Approved, in-window, unexpired and rights-cleared Malayalam news becomes the next eligible item after the current song finishes; it may preempt an intro, but must never cut off an active song.
- At news end, the active programme resumes without a second encoder or stream.
- A missing news source/evidence record cannot be marked verified.
- Duplicate news items are linked to the original; correction cancels stale queued copies.
- Part 6 cannot bypass content eligibility or start a second publisher.
- Public `/api/live` response excludes private content and rights fields.

### End-to-end and operational tests
- Full day schedule simulation across midnight in Asia/Kolkata, DST-safe timezone handling, one-off and recurring programme boundaries.
- Simultaneous news/programme events and overlapping programme conflict report.
- 24-hour local playout soak followed by independent remote listener decode checks (on the real target host).
- Inject encoder crash, disk-full, invalid credentials, network loss, stale watchdog, FFprobe unavailable and process restart.
- Verify exactly one publisher process and one mount source throughout recovery.
- Restore state and media from backups; verify hashes and rights metadata.
- Verify fail-closed behaviour when database, source registry or rights evidence is unavailable.

## Mandatory fixtures

Use synthetic metadata and generated/silent test tones only; do not commit copyrighted music, actual news recordings, credentials, private evidence or real listener data. Test fixtures must be clearly marked non-production and must never be discoverable by the production media scanner.

## Malayalam language validation

Automated script detection is a lint, not proof of language or meaning. Test Malayalam Unicode ranges and mixed-script thresholds, but require human editorial review and human listening for all production news. Verify that corrections and attribution are Malayalam. Do not claim speech-language accuracy without a separately evaluated model and human QA.

## Rights test matrix

| Case | Expected result |
|---|---|
| approved, current, matching India territory and online linear use | eligible |
| approved but territory excludes India | reject |
| approved but only on-demand, not linear stream | reject |
| pending or evidence missing | reject |
| expired at current time | reject |
| revoked after playlist approval | reject at playout boundary |
| file hash differs from approved record | quarantine/reject |
| use/territory not specified | reject |
| licence has attribution/edit restrictions not satisfied | reject pending review |

## News test matrix

| Case | Expected result |
|---|---|
| Malayalam script, verified source, evidence, editor and audio review | eligible subject to rights |
| `language=ml` but English narration | reject |
| Malayalam script with unsupported claim | reject |
| source URL is a social repost only | reject as sole verification |
| primary-source release with attribution | report as attributed statement, not independent proof |
| duplicate with new timestamp but same story | link/update; do not falsely label as new |
| source timestamp absent | mark unknown; do not invent |
| correction issued | cancel queued stale version and retain audit history |
| news licence/reuse basis unclear | do not reproduce or broadcast |

## Launch release checklist

- [ ] Part 4 tests pass on supported Python versions and real host.
- [ ] Part 5 tests implemented and pass; evidence and rights review complete.
- [ ] Part 6 acceptance tests pass; permissions and audit review complete.
- [ ] Every production media asset has matching hash, metadata and approved rights.
- [ ] News source registry and each bulletin's evidence/reuse basis are approved.
- [ ] Malayalam editorial and audio review complete for every queued bulletin.
- [ ] No programme conflicts remain unresolved.
- [ ] Approved fallback assets exist and have valid rights.
- [ ] Independent listener decoder confirms real audio; local process health alone is insufficient.
- [ ] One publisher/mount ownership verified; no second stream.
- [ ] 24-hour soak, restart/failure tests, backup/restore and security review complete.
- [ ] Website player uses the verified public stream and public status API only.
- [ ] Station management signs off. Until every mandatory item is checked, do not start live broadcasting.
