# Part 7 — Automated Malayalam News Desk foundation

**Status:** foundation utilities; not a live collector or production approval.  
**Station timezone:** Asia/Kolkata.  
**Bulletin cadence:** every 30 minutes at :00 and :30.  
**Target bulletin duration:** 600 seconds (10 minutes).

## Existing Part 5 controls reused

Part 5 remains authoritative for the reviewed source registry, rights/reuse basis,
evidence hashes, source publication/retrieval timestamps, editorial approval,
separate audio review, expiry, correction/withdrawal, duplicate source URL and
normalised-headline checks, and the final fail-closed pre-playout decision.
Use `ops/content_governance_admin.py`; do not create a parallel approval database.

The candidate source register in `docs/part5-news-source-register.md` is a
research list only. Its official URLs are not approved feeds, scraping endpoints,
or broadcast permissions. Candidate collection is manual/operator initiated
until a source-specific feed/API and its terms are independently verified and
approved. This module does not fetch URLs or invent endpoints.

## Foundation utilities

`engine/newsroom.py` provides:

- Exact registered-domain validation for an operator-supplied HTTPS source URL.
- Timezone-aware source publication and retrieval timestamps; publication cannot
  be later than retrieval.
- SHA-256 evidence digest format validation.
- Malayalam Unicode-script gate; this is not semantic, factual or spoken-language
  verification.
- Similar-headline detection using token Jaccard similarity. Matches are flags
  for human review, never automatic merges or story rejection.
- Asia/Kolkata :00/:30 schedule-boundary and exact 10-minute window validation.
- Local `ffprobe` integration and JSON report validation for a 600-second audio
  asset (±2 seconds), with an audio stream, codec, sample rate and channel count.
- Script-length estimate for production planning only. It is not proof of
  spoken duration; the rendered audio must pass ffprobe and human listening.
- Scheduler hint that lets an active song finish, then gives approved due news
  priority over the station intro. This helper does not mutate the live scheduler.

## Editorial workflow

1. Operator opens an official source directly and verifies its identity against
   the Part 5 source registry. No search snippet, social repost or forwarded
   message is treated as evidence.
2. Operator records the exact item URL, source publication time, retrieval time,
   evidence reference and SHA-256 digest. Source reuse/broadcast rights must be
   explicitly reviewed; public availability is not permission.
3. Create the candidate with the existing Part 5 CLI. Record attribution and
   distinguish an official statement from independently established fact.
4. Check similar-story flags and compare material claims, names, places, numbers
   and dates against the evidence. Conflicting or high-risk claims stay pending
   for human editorial review; do not broadcast them as verified.
5. A Malayalam editor writes an original Malayalam summary/script. Do not copy a
   broadcaster's script/audio. Human review checks meaning, names, numbers,
   dates, attribution, context and pronunciation.
6. Produce speech only through an explicitly authorised voice service/account or
   an approved human recording. No voice provider, external account or feed is
   configured by this foundation. Retain provider/voice/licence approval in the
   station's private operational records.
7. Run local ffprobe duration/stream checks; then a human listener confirms
   Malayalam speech, intelligibility, clipping, silence, levels, pronunciation
   and edit quality. A passing probe is not audio-quality certification.
8. Register the approved audio asset and rights in Part 5. Editorial and audio
   reviewers must be distinct named people. Schedule only after all gates pass.
9. If no safe, current 10-minute bulletin is ready, do not fill the slot with
   generated or stale news. Continue music.

## Scheduling contract and unresolved adapter

- Planned slots are every 30 minutes in Asia/Kolkata, at :00 and :30.
- Each scheduled bulletin window is exactly 10 minutes.
- Due approved news is higher priority than the RF983 intro.
- An ongoing song must finish before news begins. The scheduler must not cut the
  song short. The next decision boundary may therefore be later than the nominal
  slot; the release adapter must define a bounded lateness/skip policy and must
  not overlap the next bulletin.
- An unapproved, expired, withdrawn, rights-unclear or stale item is not playable.
- If no approved bulletin is available, the normal music rotation continues.

The existing Part 4 scheduler currently stores Malayalam news items and orders
news above programmes. Existing README documentation describes news preemption
during active media. The new helper defines the requested song-boundary policy,
but it is not wired into the live playout loop in this PR. A scheduler-owner
review is required before changing runtime semantics; do not treat this branch
as proof that song-safe handoff is active.

## Validation

Run:

```sh
python -m unittest discover -s engine/tests -p 'test_newsroom.py' -v
python -m unittest discover -s engine/tests -v
python -m compileall -q engine ops
```

Tests use synthetic strings and synthetic ffprobe JSON. They do not fetch real
news, validate legal permission, certify facts, synthesise speech, or prove
target-host playback.

## Launch blockers

- No source-specific automated feed/API has been approved or configured.
- No voice-generation provider/account or human recording workflow has been
  selected and approved.
- The live scheduler is not yet wired to the song-boundary helper.
- A real 10-minute Malayalam recording, ffprobe result and human audio sign-off
  are still required.
- Source permissions, named editorial operators, high-risk review policy and
  target-host end-to-end acceptance remain operational decisions.
