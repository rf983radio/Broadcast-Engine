# Part 5 — Current Schedule-Aware Playout Contract

## Behaviour on the current main branch

- The engine uses one persistent FFmpeg encoder and one Icecast source connection. Media-item transitions do not intentionally create a second publisher or listener stream.
- Scheduling decisions are made at media-item boundaries. Eligible due Malayalam news has priority in the next-play decision.
- If a bulletin becomes due while music, fallback audio, programme media, or another bulletin is already playing, the active item is allowed to finish. The next planner decision can then select eligible due news. An active song is never cut short for a news bulletin.
- A currently playing bulletin is not restarted merely because its schedule entry remains due. Another bulletin does not interrupt the current bulletin.
- Programme playlist changes apply at media-item boundaries; a programme start does not cut a song in half.
- Schedule calculations use the station timezone, `Asia/Kolkata`.

## Intro policy and pending integration

The project-level Part 1 contract specifies quarter-hour station-intro slots, but the current Part 5 content-governance policy says there must be no recurring station-intro playback. That policy conflict is tracked in [issue #462](https://github.com/rf983radio/Broadcast-Engine/issues/462).

The current main-branch playout loop does not poll for a newly due bulletin during an active intro. PR #461 proposes intro-only pre-emption before the next PCM chunk is sent to the encoder, while preserving active songs and programmes. That proposed behaviour remains unmerged and must not be treated as current-main behaviour until the Part 1/Part 5 policy decision is resolved and the candidate is accepted.

## Timing and limitations

This is media-boundary scheduling, not a hard real-time guarantee. If news becomes due during a long media item, it waits until that item reaches EOF. Target-host transition latency, decoder shutdown, Icecast continuity and audible behaviour require separate rehearsal and measurement.

This document describes code-level behaviour only. It does not provision Icecast, configure public URLs, verify editorial news audio or rights, establish a production host, or prove 24/7 operation. Schedule overlap reports remain advisory.

## Validation

Run from the repository root:

```sh
python -m unittest engine.tests.test_playout engine.tests.test_automation -v
python -m unittest discover -s engine/tests -v
python -m unittest discover -s ops/tests -v
```
