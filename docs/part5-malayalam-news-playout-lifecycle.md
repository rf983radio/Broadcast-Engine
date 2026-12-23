# Part 5 — Malayalam news playout lifecycle

**Station timezone:** `Asia/Kolkata`  
**News cadence:** every 30 minutes (:00 and :30)  
**Target bulletin length:** 600 seconds (10 minutes)  
**Runtime owner:** the existing Part 4 SQLite automation store and single playout process

## Runtime contract

1. A scheduled Malayalam bulletin becomes pending at its configured start time.
2. A pending bulletin remains eligible after its nominal ten-minute schedule window. It is not silently lost because a song ran long.
3. The currently playing item is allowed to reach decoder EOF. A newly due bulletin never terminates an active song, intro, fallback item, or bulletin.
4. At the next item boundary, the oldest eligible pending Malayalam bulletin is selected before intro or music.
5. The bulletin is marked complete only after the decoder exits successfully and has emitted audio.
6. A media-resolution, media-probe, or decoder failure is persisted. The runtime retries after 60 seconds, then 120 seconds, and marks the bulletin terminally failed after the third failed attempt. Terminal failures no longer starve the music rotation.
7. The existing 15-minute station intro logic runs after news. If an intro slot became due during news, it is selected immediately after the bulletin; if multiple intro slots were missed, existing slot-history logic coalesces them to the latest eligible quarter-hour slot.
8. After the intro, normal music rotation resumes.

## Persistence and recovery

The `news_play_state` table is an additive, idempotent migration in the existing automation SQLite database. It stores only playback lifecycle state:

- `retry`: pending retry with an absolute UTC `next_attempt_at`;
- `completed`: successful decoder completion timestamp;
- `failed`: terminal failure after the retry limit, with a bounded diagnostic reason.

No second queue database, scheduler process, publisher, encoder, or Icecast mount is created. The existing process lock remains the single-publisher guard.

If the process or host crashes before completion is persisted, the bulletin remains pending and may be replayed after restart. This is intentionally at-least-once recovery: an abrupt crash at the exact completion boundary cannot be made exactly-once without a transactional acknowledgement from the external stream consumer.

Rights and Part 5 content-governance checks remain ahead of media decode. A policy rejection is not recorded as a media failure; the item remains pending until the operator resolves the policy/configuration blocker.

## Verification boundaries

Unit tests cover late pending bulletins, successful completion idempotency, bounded retries, song-safe boundary selection, and intro-after-news handoff/coalescing. These are deterministic scheduler tests, not a live broadcast test.

Before production authorization, operators must still verify:
- each scheduled bulletin is an approved, current, Malayalam-only 600-second asset;
- rights and editorial/audio approvals are current;
- the target host has the expected media and dependencies;
- an end-to-end stream soak confirms the one Icecast source remains continuous;
- real audio is listened to and signed off by an operator.

No production service is started by these code changes.
